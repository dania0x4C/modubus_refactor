"""개선 루프: 실패 사례 → AI 개선안 → 코드 검증 → 평가 게이트 → 채택한 것만 반영.

모델을 다시 학습시키는 것이 아니라, 검증된 지식이 쌓이는 구조다.
  지명 사전(eval/aliases.json) : 원문 지명 → 도로망 교차로. AI는 도로망에 실제 있는 후보 중에서만 고른다.
  해석 예시(eval/examples.json): 원문 → 올바른 정리. 프롬프트에 예시로 붙는다. 원문에 없는 말은 거부.
반영 조건 (평가 게이트): 정답 데이터(eval/incidents.json) 전체를 다시 돌려
  - 맞던 필드가 하나라도 틀리면 거부
  - 등급이 내려간 구간, 사라진 영향 정류장이 하나라도 있으면 거부
모든 시도(채택·거부·이유)는 eval/improve_log.json에 남는다.

  python improve.py                  # 검수 목록(analyze.py가 쌓음)의 대기 건 처리
  python improve.py --from-eval      # 정답 데이터에서 실패를 찾아 검수 목록에 넣고 처리
  python improve.py --max 3          # 이번 실행에서 처리할 최대 건수 (AI 호출 비용 제한)
  python improve.py --only 1102520   # 특정 통제만
"""
import argparse
import datetime
import json
import math
import re
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel, Field

from config import CACHE, NAME_SEARCH_RADIUS, ROOT, env
from extract import Segment, ai_extract, load_examples, EXAMPLES_FILE
from locate import ALIASES_FILE, core, load_aliases, locate_incident
from network import Network, acc_to_tm
from stops import affected_stops

IMPROVER_MODEL = 'claude-opus-5-5'
QUEUE = CACHE.parent / 'review_queue.json'
LOG = ROOT / 'eval' / 'improve_log.json'
GOLD = ROOT / 'eval' / 'incidents.json'


# ---------- 실패 수집 ----------
def failures(item):
    """분석 결과(통제 1건)에서 배울 거리가 있는 실패를 뽑는다"""
    out = []
    for s in item['segments']:
        seg = s['segment']
        for e, place in zip(s.get('endpoints') or [], (seg['start'], seg['end'])):
            if place and (e is None or not e['sure']):
                out.append({'kind': '지명 못 찾음' if e is None else '지명 근거 약함', 'road': seg['road'], 'place': place,
                            'segment': seg, 'detail': s['why']})
        if s['grade'] == '미특정' and not any(f['segment'] is seg for f in out):
            out.append({'kind': '미특정', 'road': seg['road'], 'place': seg['start'] or seg['end'] or seg['point'] or '',
                        'segment': seg, 'detail': s['why']})
        for m in s.get('merged', []):
            if m.get('unlocated'):
                for place in (m['start'], m['end']):
                    if place:
                        out.append({'kind': '합쳐진 줄의 지명 못 찾음', 'road': m['road'], 'place': place, 'segment': m,
                                    'detail': m.get('why', [])})
    return out


def load_queue():
    return json.loads(QUEUE.read_text()) if QUEUE.exists() else {}


def save_queue(q):
    QUEUE.parent.mkdir(parents=True, exist_ok=True)
    QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=1))


# ---------- AI 개선안 ----------
class AliasFix(BaseModel):
    road: str
    place: str = Field(description='원문에 나온 지명 그대로')
    node: str = Field(description='후보 목록의 node_id 중 하나')


class Proposal(BaseModel):
    kind: Literal['지명 사전', '해석 예시', '고칠 수 없음']
    aliases: list[AliasFix] = Field(description="kind='지명 사전'일 때")
    segments: list[Segment] = Field(description="kind='해석 예시'일 때 원문 전체의 올바른 정리")
    reason: str
    confidence: Literal['높음', '보통', '낮음']


IMPROVER_SYSTEM = """서울시 도로 통제 분석 파이프라인의 실패 사례를 보고 개선안을 하나 낸다.
- 지명을 도로망에서 못 찾았거나 근거가 약하면: kind='지명 사전'. 반드시 주어진 후보 node_id 중에서 고른다. 확신이 없으면 고르지 않는다.
- 원문 정리 자체가 틀렸으면: kind='해석 예시'. 원문 전체를 올바르게 정리한다. 원문에 없는 말을 지어내지 않는다.
- 위 둘로 고칠 수 없거나 원문만으로 알 수 없으면: kind='고칠 수 없음'. 억지로 고치지 않는 것이 더 낫다.
- reason에 근거를 짧게 쓴다."""


def candidates(net, road, acc_pt, k=25):
    """원문 도로에 붙은 이름 있는 노드 (통제 좌표에서 가까운 순)"""
    c = [(math.dist(net.nodes[n]['pt'], acc_pt), n) for n in net.road_nodes(road)
         if net.named(n) and math.dist(net.nodes[n]['pt'], acc_pt) <= NAME_SEARCH_RADIUS]
    return [{'node_id': n, 'name': net.nodes[n]['name'], 'dist_from_incident_m': round(d)} for d, n in sorted(c)[:k]]


def propose(client, net, case, current_segments):
    inc = case['incident']
    acc_pt = acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y'])
    ctx = {'원문': inc['acc_info'], '현재 정리': [s.model_dump() for s in current_segments],
           '실패': {'종류': case['kind'], '도로': case['road'], '지명': case['place'], '이유': case['detail']},
           '도로망 후보(원문 도로 위 교차로)': candidates(net, case['road'], acc_pt)}
    res = client.messages.parse(model=IMPROVER_MODEL, max_tokens=8000, system=IMPROVER_SYSTEM,
                                messages=[{'role': 'user', 'content': json.dumps(ctx, ensure_ascii=False)}], output_format=Proposal)
    return res.parsed_output, ctx['도로망 후보(원문 도로 위 교차로)']


# ---------- 코드 검증 ----------
def norm(s):
    return re.sub(r'\s', '', s or '')


def validate(net, case, p, cands):
    """개선안이 지어낸 것이 없고, 넣었을 때 그 건이 실제로 나아지는지"""
    inc = case['incident']
    text = norm(inc['acc_info'])
    if p.kind == '고칠 수 없음':
        return False, 'AI가 고칠 수 없다고 판단', None, None
    if p.kind == '지명 사전':
        ok_ids = {c['node_id'] for c in cands}
        bad = [a.node for a in p.aliases if a.node not in ok_ids]
        if not p.aliases or bad:
            return False, f'후보에 없는 노드 {bad}', None, None
        if any(norm(a.place) not in text for a in p.aliases):
            return False, '원문에 없는 지명', None, None
        new_aliases = load_aliases() + [{'road': a.road, 'place': a.place, 'node': a.node, 'node_name': net.nodes[a.node]['name'],
                                         'sure': core(a.place)[:3] in net.nodes[a.node]['name'], 'by': IMPROVER_MODEL,
                                         'reason': p.reason, 'added': datetime.date.today().isoformat()} for a in p.aliases]
        new_examples = load_examples()
    else:
        for s in p.segments:
            for f in (s.road, s.start, s.end, s.point):
                if f and norm(f) not in text:
                    return False, f'원문에 없는 말: {f}', None, None
        new_aliases = load_aliases()
        new_examples = load_examples() + [{'text': inc['acc_info'], 'segments': [s.model_dump() for s in p.segments],
                                           'by': IMPROVER_MODEL, 'reason': p.reason, 'added': datetime.date.today().isoformat()}]
    before = case_score(net, inc, load_examples(), load_aliases())
    after = case_score(net, inc, new_examples, new_aliases)
    if after <= before:
        return False, f'그 건이 나아지지 않음 (점수 {before} → {after})', None, None
    return True, f'그 건 점수 {before} → {after}', new_examples, new_aliases


def case_score(net, inc, examples, aliases):
    """한 건의 상태 점수: 확정 2점, 추정 1점, 위치 찾은 합쳐진 줄 1점, 근거 약한 끝점 -1점"""
    segs, _ = ai_extract(inc['acc_info'], examples=examples)
    loc = locate_incident(net, inc, segs, aliases)
    score = 0
    for s in loc['segments']:
        score += {'확정': 2, '추정': 1}.get(s['grade'], 0)
        score -= sum(1 for e in s.get('endpoints') or [] if e and not e['sure'])
        score -= sum(1 for m in s.get('merged', []) if m.get('unlocated'))
    return score


# ---------- 평가 게이트 ----------
def gold_state(net, examples, aliases):
    """정답 데이터 전체의 상태: 맞은 필드 집합, 구간 등급, 영향 정류장"""
    from evaluate import FIELDS, same
    correct, grades, stops = set(), {}, {}
    for it in json.load(open(GOLD))['items']:
        inc = it['incident']
        segs, _ = ai_extract(inc['acc_info'], examples=examples)
        pred = [s.model_dump() for s in segs]
        for k, a in enumerate(it['answer_segments']):
            g = max(pred, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
            for f in FIELDS:
                ok = g is not None and ((g[f] == a[f]) if f in ('direction', 'closure') else ((not g[f]) if a[f] is None else same(g[f], a[f])))
                if ok:
                    correct.add((inc['acc_id'], k, f))
        for s in locate_incident(net, inc, segs, aliases)['segments']:
            key = f"{inc['acc_id']}|{s['segment']['road']}"
            grades[key] = s['grade']
            if s['grade'] != '미특정':
                stops[key] = {st['arsId'] for st in affected_stops(net, s['links'], s.get('loose_points', ()))}
    return correct, grades, stops


RANK = {'미특정': 0, '추정': 1, '확정': 2}


def gate(before, after):
    """새로 틀린 것이 하나라도 있으면 거부"""
    problems = []
    lost = before[0] - after[0]
    if lost:
        problems.append(f'맞던 필드가 틀림: {sorted(lost)}')
    for k, g in before[1].items():
        if RANK.get(after[1].get(k, '미특정'), 0) < RANK[g]:
            problems.append(f'등급 내려감: {k} {g} → {after[1].get(k)}')
    for k, st in before[2].items():
        gone = st - after[2].get(k, set())
        if gone:
            problems.append(f'영향 정류장 사라짐: {k} {sorted(gone)}')
    gained = {'필드': len(after[0] - before[0]),
              '등급 오름': sum(RANK[after[1][k]] > RANK.get(before[1].get(k, '미특정'), 0) for k in after[1]),
              '정류장 추가': sum(len(after[2][k] - before[2].get(k, set())) for k in after[2])}
    return not problems, problems, gained


# ---------- 실행 ----------
def main(from_eval, limit, only=None):
    net = Network()
    q = load_queue()
    if from_eval:
        for it in json.load(open(GOLD))['items']:
            inc = it['incident']
            segs, _ = ai_extract(inc['acc_info'])
            item = {'acc_id': inc['acc_id'], **locate_incident(net, inc, segs)}
            for f in failures(item):
                key = f"{inc['acc_id']}|{f['road']}|{f['place']}|{f['kind']}"
                q.setdefault(key, {**f, 'acc_id': inc['acc_id'], 'incident': inc, 'status': '대기'})
        save_queue(q)
    pending = [k for k, v in q.items() if v['status'] == '대기' and (not only or only in k)][:limit]
    print(f'검수 목록 {len(q)}건, 이번에 처리 {len(pending)}건')
    client = anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'))
    log = json.loads(LOG.read_text()) if LOG.exists() else []
    for key in pending:
        case = q[key]
        segs, _ = ai_extract(case['incident']['acc_info'])
        p, cands = propose(client, net, case, segs)
        ok, why, new_ex, new_al = validate(net, case, p, cands)
        entry = {'time': datetime.datetime.now().isoformat(timespec='seconds'), 'case': key, 'proposal': p.model_dump(),
                 'validation': why}
        if ok:
            before = gold_state(net, load_examples(), load_aliases())
            after = gold_state(net, new_ex, new_al)
            passed, problems, gained = gate(before, after)
            entry['gate'] = {'통과': passed, '문제': problems, '좋아진 것': gained}
            if passed:
                EXAMPLES_FILE.write_text(json.dumps(new_ex, ensure_ascii=False, indent=1))
                ALIASES_FILE.write_text(json.dumps(new_al, ensure_ascii=False, indent=1))
                case['status'] = '채택'
            else:
                case['status'] = '거부(게이트)'
        else:
            case['status'] = '거부(검증)' if p.kind != '고칠 수 없음' else '보류(사람 확인)'
        log.append(entry)
        print(f"- {key}: 제안={p.kind}({p.confidence}) {p.reason[:80]}\n    검증: {why}"
              + (f"\n    게이트: {'통과 → 채택' if entry['gate']['통과'] else '거부'} {entry['gate']['문제'] or entry['gate']['좋아진 것']}" if 'gate' in entry else '')
              + f"\n    결과: {case['status']}")
    save_queue(q)
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--from-eval', action='store_true')
    ap.add_argument('--max', type=int, default=5)
    ap.add_argument('--only', help='검수 목록 키에 이 글자가 든 건만 (예: 통제 ID)')
    a = ap.parse_args()
    main(a.from_eval, a.max, a.only)
