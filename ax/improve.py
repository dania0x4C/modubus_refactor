"""개선 루프: 실패 사례 → AI 개선안 → 코드 검증 → 평가 게이트 → 채택한 것만 반영.

모델을 다시 학습시키는 것이 아니라, 검증된 지식이 쌓이는 구조다.
  지명 사전(eval/aliases.json) : 원문 지명 → 도로망 교차로. AI는 도로망에 실제 있는 후보 중에서만 고른다.
  해석 예시(eval/examples.json): 원문 → 올바른 정리. 프롬프트에 예시로 붙는다. 원문에 없는 말은 거부.
반영 조건 (평가 게이트): 정답 데이터(eval/incidents.json) 전체를 다시 돌려
  - 맞던 필드가 하나라도 틀리면 거부
  - 등급이 내려간 구간, 사라진 영향 정류장이 하나라도 있으면 거부
모든 시도(채택·거부·이유)는 eval/improve_log.json에 남는다.

자동 반영 허용 범위 (decide 함수)
  자동 채택: 지명 사전, 도로 이름 별칭 — 영향이 그 도로·그 지점으로 좁고, 정해진 후보 안에서만 고른다
  승인 대기: 해석 예시(모든 원문 해석에 영향), 확신 '낮음', 하루 자동 채택 상한(5건) 초과 → --approve로 사람이 반영
  AI가 못 바꾸는 것: 판정 기준·거리 기준·등급 규칙·코드 (사람이 전체 비교 후 변경)
  재검증(--revalidate): 평가 데이터가 늘면 채택된 규칙을 하나씩 빼 보고, 넣었을 때 나빠지는 규칙은 자동으로 끈다

  python improve.py                  # 검수 목록(analyze.py가 쌓음)의 대기 건 처리
  python improve.py --from-eval      # 정답 데이터에서 실패를 찾아 검수 목록에 넣고 처리
  python improve.py --max 3          # 이번 실행에서 처리할 최대 건수 (AI 호출 비용 제한)
  python improve.py --only 1102520   # 특정 통제만
  python improve.py --list           # 승인 대기 목록
  python improve.py --approve <키>   # 승인 대기 건을 사람이 반영 (게이트를 다시 통과해야 함)
  python improve.py --revalidate     # 채택된 규칙 전체 재검증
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
from extract import Segment, _count_today, ai_extract, load_examples, EXAMPLES_FILE
from locate import ALIASES_FILE, core, kakao_support, load_aliases, locate_incident
from network import Network, acc_to_tm
from stops import affected_stops

IMPROVER_MODEL = 'claude-opus-5-5'
QUEUE = CACHE.parent / 'review_queue.json'
LOG = ROOT / 'eval' / 'improve_log.json'
GOLD = ROOT / 'eval' / 'incidents.json'
HOLDOUT = ROOT / 'eval' / 'holdout_incidents.json'  # 처음 보는 통제 (사람 정답 없음): 게이트에서 등급·영향 정류장이 나빠지지 않는지만 본다


# ---------- 실패 수집 ----------
def failures(item):
    """분석 결과(통제 1건)에서 배울 거리가 있는 실패를 뽑는다"""
    out = []
    for s in item['segments']:
        seg = s['segment']
        if s.get('bus_free'):
            continue  # 도시고속도로: 위치를 고쳐도 승객 안내와 무관
        if s.get('road_unknown'):
            out.append({'kind': '도로 이름 못 찾음', 'road': seg['road'], 'place': seg['road'], 'segment': seg, 'detail': s['why']})
            continue
        road = s.get('road') or seg['road']  # 별칭으로 바뀐 도로망 도로 이름
        for e, place in zip(s.get('endpoints') or [], (seg['start'], seg['end'])):
            if place and (e is None or not e['sure']):
                out.append({'kind': '지명 못 찾음' if e is None else '지명 근거 약함', 'road': road, 'place': place,
                            'segment': seg, 'detail': s['why']})
        if s['grade'] == '미특정' and not any(f['segment'] is seg for f in out):
            out.append({'kind': '미특정', 'road': road, 'place': seg['start'] or seg['end'] or seg['point'] or '',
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


class RoadAliasFix(BaseModel):
    from_road: str = Field(description='원문에 나온 도로 이름 그대로')
    to_road: str = Field(description='도로 이름 후보 중 하나')


class Proposal(BaseModel):
    kind: Literal['지명 사전', '도로 이름', '해석 예시', '고칠 수 없음']
    aliases: list[AliasFix] = Field(description="kind='지명 사전'일 때")
    road_aliases: list[RoadAliasFix] = Field(description="kind='도로 이름'일 때")
    segments: list[Segment] = Field(description="kind='해석 예시'일 때 원문 전체의 올바른 정리")
    reason: str
    confidence: Literal['높음', '보통', '낮음']


IMPROVER_SYSTEM = """서울시 도로 통제 분석 파이프라인의 실패 사례를 보고 개선안을 하나 낸다.
- 지명을 도로망에서 못 찾았거나 근거가 약하면: kind='지명 사전'. 반드시 주어진 후보 node_id 중에서 고른다. 확신이 없으면 고르지 않는다.
  후보에는 원문 도로 위 교차로와, 그 도로와 맞닿은 다른 도로의 교차로(other_roads 표시)가 있다.
- 원문 도로 이름이 도로망에 없으면: kind='도로 이름'. 도로 이름 후보(통제 좌표 근처) 중 같은 도로를 고른다.
- 원문 정리 자체가 틀렸으면: kind='해석 예시'. 원문 전체를 올바르게 정리한다. 원문에 없는 말을 지어내지 않는다.
- 위 둘로 고칠 수 없거나 원문만으로 알 수 없으면: kind='고칠 수 없음'. 억지로 고치지 않는 것이 더 낫다.
- reason에 근거를 짧게 쓴다."""


def candidates(net, road, acc_pt):
    """고를 수 있는 노드: 원문 도로 위 이름 있는 교차로 + 그 교차로 150m 안의 다른 도로 교차로 (통제 좌표에서 가까운 순).
    다른 도로 쪽 후보 추가 이유: '원형 분수대'(덕수궁길·정동길 로터리)처럼 원문 도로 밖에 붙은 노드를 못 고르던 문제"""
    own = {n for n in net.road_nodes(road) if math.dist(net.nodes[n]['pt'], acc_pt) <= NAME_SEARCH_RADIUS}
    near = set()
    for n in own:
        for _, lid in net.near_links(net.nodes[n]['pt'], 150):
            for m in (net.links[lid]['f'], net.links[lid]['t']):
                if m in net.nodes and m not in own and math.dist(net.nodes[m]['pt'], net.nodes[n]['pt']) <= 150:
                    near.add(m)
    # 원문 도로 교차로를 먼저(최대 25), 다른 도로 쪽은 따로(최대 15). 한데 섞어 자르면 원문 도로 후보가 밀려난다 (시험 A에서 발견)
    dist = lambda n: math.dist(net.nodes[n]['pt'], acc_pt)
    picked = sorted((n for n in own if net.named(n)), key=dist)[:25] + sorted((n for n in near if net.named(n)), key=dist)[:15]
    res = []
    for n in picked:
        d = dist(n)
        c = {'node_id': n, 'name': net.nodes[n]['name'], 'dist_from_incident_m': round(d)}
        if n not in own:
            c['other_roads'] = sorted(_roads_of(net, n))
        res.append(c)
    return res


def _roads_of(net, n):
    return {net.links[lid]['road'] for _, lid in net.near_links(net.nodes[n]['pt'], 5)} - {''}


def road_candidates(net, acc_pt, k=15):
    """통제 좌표 500m 안 도로 이름 (가까운 순)"""
    seen = []
    for _, lid in net.near_links(acc_pt, 500):
        r = net.links[lid]['road']
        if r and r not in seen:
            seen.append(r)
    return seen[:k]


def propose(client, net, case, current_segments):
    inc = case['incident']
    acc_pt = acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y'])
    ctx = {'원문': inc['acc_info'], '현재 정리': [s.model_dump() for s in current_segments],
           '실패': {'종류': case['kind'], '도로': case['road'], '지명': case['place'], '이유': case['detail']},
           '교차로 후보': candidates(net, case['road'], acc_pt) if case['road'] in net.road_links else [],
           '도로 이름 후보': road_candidates(net, acc_pt)}
    _count_today()  # 하루 AI 호출 한도를 원문 정리와 같이 쓴다
    res = client.messages.parse(model=IMPROVER_MODEL, max_tokens=8000, system=IMPROVER_SYSTEM,
                                messages=[{'role': 'user', 'content': json.dumps(ctx, ensure_ascii=False)}], output_format=Proposal)
    return res.parsed_output, ctx['교차로 후보']


# ---------- 코드 검증 ----------
def norm(s):
    return re.sub(r'\s', '', s or '')


def validate(net, case, p, cands):
    """개선안이 지어낸 것이 없고, 넣었을 때 그 건이 실제로 나아지는지"""
    inc = case['incident']
    text = norm(inc['acc_info'])
    if p.kind == '고칠 수 없음':
        return False, 'AI가 고칠 수 없다고 판단', None, None
    if p.kind == '도로 이름':
        roads = road_candidates(net, acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y']))
        bad = [a.to_road for a in p.road_aliases if a.to_road not in roads]
        if not p.road_aliases or bad:
            return False, f'후보에 없는 도로 이름 {bad}', None, None
        if any(norm(a.from_road) not in text for a in p.road_aliases):
            return False, '원문에 없는 도로 이름', None, None
        new_aliases = load_aliases() + [{'type': 'road', 'from': a.from_road, 'to': a.to_road, 'by': IMPROVER_MODEL,
                                         'reason': p.reason, 'added': datetime.date.today().isoformat()} for a in p.road_aliases]
        new_examples = load_examples()
    elif p.kind == '지명 사전':
        ok_ids = {c['node_id'] for c in cands}
        bad = [a.node for a in p.aliases if a.node not in ok_ids]
        if not p.aliases or bad:
            return False, f'후보에 없는 노드 {bad}', None, None
        if any(norm(a.place) not in text for a in p.aliases):
            return False, '원문에 없는 지명', None, None
        acc_pt = acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y'])
        new_aliases = load_aliases()
        for a in p.aliases:
            # 확실(sure)의 근거는 AI 설명이 아니라 독립 근거: 교차로 이름이 지명과 겹치거나, 카카오 검색 결과가 그 교차로 근처에 있음
            name_ok = core(a.place)[:3] in net.nodes[a.node]['name']
            support = None if name_ok else kakao_support(net, a.place, a.node, acc_pt)
            new_aliases.append({'type': 'place', 'road': a.road, 'place': a.place, 'node': a.node, 'node_name': net.nodes[a.node]['name'],
                                'sure': bool(name_ok or support), 'support': '교차로 이름' if name_ok else (f'카카오 {support[0]} {support[1]}m' if support else None),
                                'by': IMPROVER_MODEL, 'reason': p.reason, 'added': datetime.date.today().isoformat()})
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


# ---------- 자동 반영 허용 범위 ----------
AUTO_KINDS = {'지명 사전', '도로 이름'}
DAILY_AUTO_LIMIT = 5


def decide(p, adopted_today):
    """게이트를 통과한 개선안을 바로 반영할지, 사람 승인을 기다릴지"""
    if p.kind not in AUTO_KINDS:
        return '승인 대기', '해석 예시는 모든 원문 해석에 영향 → 사람 승인'
    if p.confidence == '낮음':
        return '승인 대기', 'AI 확신 낮음 → 사람 승인'
    if adopted_today >= DAILY_AUTO_LIMIT:
        return '승인 대기', f'오늘 자동 채택 상한({DAILY_AUTO_LIMIT}건) 도달 → 사람 승인'
    return '채택', '영향 범위가 좁고 후보 안에서 고름 → 자동 반영'


def delta_of(new_ex, new_al):
    """검증에 쓴 목록에서 새로 들어간 항목만 (파일에는 꺼진 항목까지 포함해 덧붙인다)"""
    return {'examples': new_ex[len(load_examples()):], 'aliases': new_al[len(load_aliases()):]}


def persist(delta):
    ex = load_examples(include_inactive=True) + delta['examples']
    al = load_aliases(include_inactive=True) + delta['aliases']
    EXAMPLES_FILE.write_text(json.dumps(ex, ensure_ascii=False, indent=1))
    ALIASES_FILE.write_text(json.dumps(al, ensure_ascii=False, indent=1))


def adopted_today(log):
    today = datetime.date.today().isoformat()
    return sum(1 for e in log if e.get('status') == '채택' and e['time'].startswith(today))


def case_score(net, inc, examples, aliases):
    """한 건의 상태 점수: 확정 4, 추정·버스 무관 2, 근거 약한 끝점 -1, 위치 못 찾은 합쳐진 줄 -1.
    미특정 → 추정(근거 약함)은 0 → 1로 개선, 약한 근거를 다른 약한 근거로 바꾸기만 하면 개선 아님"""
    segs, _ = ai_extract(inc['acc_info'], examples=examples)
    loc = locate_incident(net, inc, segs, aliases)
    score = 0
    for s in loc['segments']:
        score += {'확정': 4, '추정': 2}.get(s['grade'], 0) + (2 if s.get('bus_free') else 0)
        score -= sum(1 for e in s.get('endpoints') or [] if e and not e['sure'])
        score -= sum(1 for m in s.get('merged', []) if m.get('unlocated'))
    return score


# ---------- 평가 게이트 ----------
def grade_of(s):
    return '버스 무관' if s.get('bus_free') else s['grade']


def gold_state(net, examples, aliases):
    """평가 데이터 전체의 상태: 맞은 필드 집합(정답 8건), 구간 등급·영향 정류장(정답 8건 + 처음 보는 31건)"""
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
    hold = json.load(open(HOLDOUT))['items'] if HOLDOUT.exists() else []
    for it in hold:  # 처음 보는 통제: 다른 모델(Opus) 참고 정리와 맞던 필드도 지킨다
        inc = it['incident']
        segs, _ = ai_extract(inc['acc_info'], examples=examples)
        pred = [s.model_dump() for s in segs]
        for k, a in enumerate(it.get('reference_segments') or []):
            g = max(pred, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
            for f in FIELDS:
                ok = g is not None and ((g[f] == a[f]) if f in ('direction', 'closure') else ((not g[f]) if not a[f] else same(g[f], a[f])))
                if ok:
                    correct.add(('H', inc['acc_id'], k, f))
    items = [it['incident'] for it in json.load(open(GOLD))['items']] + [it['incident'] for it in hold]
    for inc in items:
        segs, _ = ai_extract(inc['acc_info'], examples=examples)
        for s in locate_incident(net, inc, segs, aliases)['segments']:
            key = f"{inc['acc_id']}|{s['segment']['road']}|{s['segment']['start']}|{s['segment']['end']}"
            grades[key] = grade_of(s)
            if s['grade'] != '미특정':
                stops[key] = {st['arsId'] for st in affected_stops(net, s['links'], s.get('loose_points', ()))}
    return correct, grades, stops


RANK = {'미특정': 0, '추정': 1, '버스 무관': 1, '확정': 2}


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
def main(from_eval, limit, only=None, keys=None):
    """검수 목록의 대기 건 처리. keys가 있으면 그 건만 (analyze.py가 방금 나온 실패만 넘길 때). 결과 개수를 돌려준다."""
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
    pending = [k for k, v in q.items() if v['status'] == '대기' and (not only or only in k) and (keys is None or k in keys)][:limit]
    result = {'처리': len(pending), '채택': 0, '승인 대기': 0, '보류': 0, '거부': 0}
    if not pending:
        return result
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
                delta = delta_of(new_ex, new_al)
                status, policy = decide(p, adopted_today(log))
                entry['policy'] = policy
                case['status'] = status
                result[status] += 1
                if status == '채택':
                    persist(delta)
                else:
                    case['pending_change'] = delta  # --approve 때 다시 게이트를 거쳐 반영
            else:
                case['status'] = '거부(게이트)'
                result['거부'] += 1
        else:
            case['status'] = '거부(검증)' if p.kind != '고칠 수 없음' else '보류(사람 확인)'
            result['보류' if p.kind == '고칠 수 없음' else '거부'] += 1
        entry['status'] = case['status']
        log.append(entry)
        print(f"- {key}: 제안={p.kind}({p.confidence}) {p.reason[:80]}\n    검증: {why}"
              + (f"\n    게이트: {'통과' if entry['gate']['통과'] else '거부'} {entry['gate']['문제'] or entry['gate']['좋아진 것']}" if 'gate' in entry else '')
              + (f"\n    허용 범위: {entry['policy']}" if 'policy' in entry else '')
              + f"\n    결과: {case['status']}")
    save_queue(q)
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1))
    return result


def approve(key):
    """승인 대기 건을 사람이 반영. 그 사이 규칙이 바뀌었을 수 있으므로 게이트를 다시 거친다"""
    net, q = Network(), load_queue()
    case = q.get(key)
    if not case or case['status'] != '승인 대기':
        return print('승인 대기 건이 아님:', key)
    d = case['pending_change']
    before = gold_state(net, load_examples(), load_aliases())
    after = gold_state(net, load_examples() + d['examples'], load_aliases() + d['aliases'])
    passed, problems, gained = gate(before, after)
    if passed:
        persist(d)
        case['status'] = '채택(사람 승인)'
    print('게이트', '통과 → 반영' if passed else '거부', problems or gained)
    save_queue(q)


def revalidate():
    """채택된 규칙을 하나씩 빼 보고, 그 규칙이 있을 때 평가 데이터가 나빠지면 끈다 (active=false)"""
    net = Network()
    changed = False
    for kind, path, loader in (('지명·도로 이름', ALIASES_FILE, load_aliases), ('해석 예시', EXAMPLES_FILE, load_examples)):
        allr = loader(include_inactive=True)
        for i, entry in enumerate(allr):
            if not entry.get('active', True):
                continue
            ex_all, al_all = load_examples(), load_aliases()
            ex_wo = [e for e in ex_all if e is not entry and e != entry] if kind == '해석 예시' else ex_all
            al_wo = [a for a in al_all if a != entry] if kind != '해석 예시' else al_all
            passed, problems, gained = gate(gold_state(net, ex_wo, al_wo), gold_state(net, ex_all, al_all))
            label = entry.get('place') or entry.get('from') or entry.get('text', '')[:30]
            if passed:
                print(f'유지: [{kind}] {label} (있을 때 좋아진 것 {gained})')
            else:
                allr[i] = {**entry, 'active': False, 'disabled_reason': problems, 'disabled': datetime.date.today().isoformat()}
                changed = True
                print(f'끔: [{kind}] {label} — {problems}')
        if changed:
            path.write_text(json.dumps(allr, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--from-eval', action='store_true')
    ap.add_argument('--max', type=int, default=5)
    ap.add_argument('--only', help='검수 목록 키에 이 글자가 든 건만 (예: 통제 ID)')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--approve')
    ap.add_argument('--revalidate', action='store_true')
    a = ap.parse_args()
    if a.list:
        for k, v in load_queue().items():
            if v['status'] == '승인 대기':
                print(k, '|', v.get('pending_change'))
    elif a.approve:
        approve(a.approve)
    elif a.revalidate:
        revalidate()
    else:
        main(a.from_eval, a.max, a.only)
