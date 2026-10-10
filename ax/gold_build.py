"""정답 세트 늘리기: 보관된 원문 전체에 더 강한 모델(Opus)이 따로 정답을 쓰고, 지금 쓰는 AI(Haiku)와 비교한다.
둘이 같으면 정답 후보로 인정, 다르면 사람이 볼 목록으로 보낸다. 같은 것 중 일부도 무작위로 사람이 확인한다
(두 모델이 같이 틀리는 경우를 재기 위해).

  python gold_build.py            # eval/gold_candidates.json, eval/gold_review.md 생성
한계: 두 모델이 같이 틀린 것은 무작위 확인으로만 드러난다. 정답을 Haiku와의 합의로 고르므로 Haiku에 유리하다.
"""
import hashlib
import json
import random

import anthropic

from config import ROOT, env
from evaluate import FIELDS, same
from extract import SYSTEM, Extraction, ai_extract
from official_check import incidents

MODEL = 'claude-opus-5-5'
GUIDE = SYSTEM + """
- 평가용 정답을 만드는 중이다. 애매하면 원문 표현을 가장 문자 그대로 따른다."""
CACHE = ROOT / 'eval' / 'gold_opus'
SPOT = 0.15   # 합의한 것 중 사람이 무작위로 확인할 비율

_client = None


def opus(text):
    global _client
    p = CACHE / (hashlib.sha1(text.encode()).hexdigest()[:16] + '.json')
    if p.exists():
        return json.loads(p.read_text())['segments'], False
    _client = _client or anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'), timeout=120, max_retries=1)
    res = _client.messages.parse(model=MODEL, max_tokens=4000, system=GUIDE,
                                 messages=[{'role': 'user', 'content': text}], output_format=Extraction)
    segs = [s.model_dump() for s in res.parsed_output.segments]
    CACHE.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'model': MODEL, 'segments': segs}, ensure_ascii=False))
    return segs, True


def field_ok(f, g, a):
    if f in ('direction', 'closure'):
        return g[f] == a[f]
    return (not g[f]) if not a[f] else same(g[f], a[f])


def diff(pred, ans):
    """ans(정답) 기준으로 다른 필드 목록. 구간 수가 다르면 그것도"""
    out = [] if len(pred) == len(ans) else [('구간 수', len(ans), len(pred))]
    for a in ans:
        g = max(pred, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
        for f in FIELDS:
            if g is None or not field_ok(f, g, a):
                out.append((f'{a["road"]}.{f}', a[f], g and g[f]))
    return out


def main():
    texts = {}
    for k, inc in incidents().items():
        t = (inc['acc_info'] or '').strip()
        if t:
            texts.setdefault(t, k)          # 같은 원문은 한 번만
    rows, calls = [], 0
    for t, k in texts.items():
        o, new = opus(t)
        calls += new
        h = [s.model_dump() for s in ai_extract(t)[0]]
        rows.append({'acc_id': k, 'text': t, 'opus': o, 'haiku': h, 'diff': diff(h, o)})
    agree = [r for r in rows if not r['diff']]
    random.Random(0).shuffle(agree)
    spot = agree[:max(1, round(len(agree) * SPOT))]
    review = [r for r in rows if r['diff']] + spot
    for r in spot:
        r['spot'] = True
    json.dump({'model': MODEL, 'items': rows}, open(ROOT / 'eval' / 'gold_candidates.json', 'w'), ensure_ascii=False, indent=1)
    lines = ['# 정답 확인 목록', '', '각 건에서 맞는 쪽을 고르거나 직접 고쳐 주세요. A = Opus, B = Haiku(지금 서비스).', '']
    for i, r in enumerate(review, 1):
        lines += [f'## {i}. {r["acc_id"]}' + (' (무작위 확인: 두 모델 같음)' if r.get('spot') else ''), '', f'원문: {r["text"]}', '']
        for name, segs in (('A', r['opus']), ('B', r['haiku'])) if not r.get('spot') else (('A=B', r['opus']),):
            for s in segs:
                lines.append(f'- {name}: 도로 {s["road"]} | 시작 {s["start"]} | 끝 {s["end"]} | 지점 {s["point"]} | {s["direction"]} | {s["closure"]}')
        if r['diff']:
            lines.append('- 다른 곳: ' + ', '.join(f'{d[0]} (A {d[1]!r} / B {d[2]!r})' for d in r['diff']))
        lines.append('')
    (ROOT / 'eval' / 'gold_review.md').write_text('\n'.join(lines))
    print(f'원문 {len(rows)} | 두 모델 같음 {len(agree)} | 다름 {len(rows) - len(agree)} | 무작위 확인 {len(spot)} | Opus 새 호출 {calls}')




# ---- 사람 확인 반영 (2026-10-10). 기준: 원문 표현이 아니라 실제 버스 영향 ----
OVERRIDES = {
    '1103082': {0: {'start': None}},                                           # 테헤란로115길이 도로, 시작 지점은 원문에 없음
    '1103251': {0: {'point': '마곡나루역 3~6번 출구 앞 도로', 'closure': '전면'}},  # 같은 행사 다른 공지에 "전면통제", 무정차·우회 안내
    '1103881': {0: {'point': '마곡나루역 3~6번 출구 앞 도로'}},
    '1103911': {0: {'closure': '차로'}},                                        # 지하차도만 전차로 통제, 지상은 버스 통과(10/10 운행 확인)
    '1103912': {0: {'closure': '차로'}},
    '1103882': {'keep': [1]},                                                  # 인도 구간은 버스 무관, 행진 경로(1개 차로)만
}


def gold():
    items = json.load(open(ROOT / 'eval' / 'gold_candidates.json'))['items']
    out = []
    for r in items:
        segs = [dict(s) for s in r['opus']]
        ov = OVERRIDES.get(r['acc_id'], {})
        if 'keep' in ov:
            segs = [segs[i] for i in ov['keep']]
        for i, ch in ov.items():
            if i != 'keep':
                segs[i].update(ch)
        out.append({'acc_id': r['acc_id'], 'text': r['text'], 'answer': segs})
    return out


def score():
    """확정 정답으로 규칙 / Haiku 그대로 / Haiku + 코드 보정 정확도"""
    from extract import rule_extract, template_extract
    from validate_review import wilson
    g = gold()
    json.dump({'basis': '실제 버스 영향 기준, Opus 정답 + 사람 확인(두 모델이 다른 14건, 무작위 19건)', 'items': g},
              open(ROOT / 'eval' / 'gold.json', 'w'), ensure_ascii=False, indent=1)
    systems = {
        '규칙(정규식)': lambda t: [s.model_dump() for s in rule_extract(t)],
        'Haiku 그대로': lambda t: [s.model_dump() for s in ai_extract(t, raw=True)[0]],
        'Haiku + 코드 보정': lambda t: [s.model_dump() for s in ai_extract(t)[0]],
    }
    tmpl = {r['acc_id'] for r in g if template_extract(r['text'])[0]}
    for name, f in systems.items():
        ok = okt = 0
        fields = fbad = 0
        for r in g:
            d = diff(f(r['text']), r['answer'])
            ok += not d
            okt += (not d) and r['acc_id'] in tmpl
            fields += max(1, len(r['answer'])) * len(FIELDS)
            fbad += len(d)
        print(f'{name}: 통제 전체 정확 {wilson(ok, len(g))}'
              f' | 정해진 형식 {okt}/{len(tmpl)} | 형식 밖 {ok - okt}/{len(g) - len(tmpl)} | 틀린 칸 비율 {fbad * 100 / fields:.1f}%')


if __name__ == '__main__':
    import sys
    score() if '--score' in sys.argv else main()
