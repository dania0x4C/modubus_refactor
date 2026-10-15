"""캐글 학습용 공통 함수 (외부 의존성 없음). 로컬 ax/scoring.py, ax/tune/common.py, extract.postprocess와 같은 규칙.
로컬과 결과가 같은지는 ax/tune/make_kaggle.py가 확인한다."""
import json
import re

FIELDS = ['road', 'start', 'end', 'point', 'direction', 'closure']


def norm(s):
    return re.sub(r'(교차로|\s)', '', s or '')


def same(a, b):
    a, b = norm(a), norm(b)
    return a == b or bool(a and b and (a in b or b in a))


def field_ok(f, g, a):
    if f in ('direction', 'closure'):
        return g[f] == a[f]
    return (not g[f]) if not a[f] else same(g[f], a[f])


def diff(pred, ans):
    out = [] if len(pred) == len(ans) else [('구간 수', len(ans), len(pred))]
    for a in ans:
        g = max(pred, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
        for f in FIELDS:
            if g is None or not field_ok(f, g, a):
                out.append((f'{a["road"]}.{f}', a[f], g and g[f]))
    return out


def target(answer):
    return json.dumps({'segments': [{f: s[f] for f in FIELDS} for s in answer]}, ensure_ascii=False)


def parse(out):
    m = re.search(r'\{.*\}', out, re.S)
    if not m:
        return None
    try:
        segs = json.loads(m.group(0)).get('segments')
    except (json.JSONDecodeError, AttributeError):
        return None
    if not isinstance(segs, list):
        return None
    res = []
    for s in segs:
        if not isinstance(s, dict):
            return None
        res.append({f: (s.get(f) if s.get(f) not in ('', 'null') else None) for f in FIELDS})
        for f, allowed in (('direction', ('한방향', '양방향', '불명')), ('closure', ('전면', '차로', '불명'))):
            if res[-1][f] not in allowed:
                res[-1][f] = '불명'
        res[-1]['road'] = res[-1]['road'] or ''
    return res


def postprocess(segs, text):
    """서비스와 같은 코드 보정: 지점형인데 지점이 비면 도로명을 지점으로, "A → B"만 있고 "양방향"이 없으면 한방향"""
    t = (text or '').replace('\r', ' ')
    out = []
    for s in segs:
        s = dict(s)
        if not s['start'] and not s['end'] and not s['point']:
            s['point'] = s['road']
        if (s['direction'] != '한방향' and s['start'] and s['end'] and '양방향' not in t
                and re.search(re.escape(s['start']) + r'\s*(→|->)\s*' + re.escape(s['end']), t)):
            s['direction'] = '한방향'
        out.append(s)
    return out


def score(rows, key='pred'):
    n = len(rows)
    ok = [r for r in rows if r[key] is not None and not diff(r[key], r['answer'])]
    nt = [r for r in rows if not r['template']]
    okn = sum(not r['template'] for r in ok)
    bad = {'direction': 0, 'closure': 0}
    for r in rows:
        for d in diff(r[key] or [], r['answer']):
            for f in bad:
                if d[0].endswith('.' + f):
                    bad[f] += 1
    return {'전체': [len(ok), n], '비정형': [okn, len(nt)], '형식 깨짐': sum(r[key] is None for r in rows),
            '방향 오류': bad['direction'], '통제 종류 오류': bad['closure']}
