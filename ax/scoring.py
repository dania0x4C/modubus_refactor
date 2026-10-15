"""해석 결과 채점 (외부 의존성 없음: 평가·정답 만들기·튜닝 실험이 함께 쓴다)."""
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
    """ans(정답) 기준으로 다른 필드 목록. 구간 수가 다르면 그것도"""
    out = [] if len(pred) == len(ans) else [('구간 수', len(ans), len(pred))]
    for a in ans:
        g = max(pred, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
        for f in FIELDS:
            if g is None or not field_ok(f, g, a):
                out.append((f'{a["road"]}.{f}', a[f], g and g[f]))
    return out
