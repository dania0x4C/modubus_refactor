"""규칙 기반 변형 문장 (API 없음, 재현 가능). 규칙은 docs/tuning.md "변형 문장 규칙" 참고.

겉모양 변형 (정답의 판단은 그대로)
  S1 구간 교체: 원문의 도로·시작·끝을 다른 정답에 나온 실제 구간(도로·시작·끝 한 묶음)으로 통째로 바꾼다 (실제로 이어지는 조합만)
  S2 날짜·시각 교체: 숫자만 다른 값으로
  S3 차로 수 교체: "N차로"의 N만 (통제 종류는 차로 그대로)
  S4 표기 변형: "→"와 "->", 괄호 앞 공백 유무
대조 변형 (판단을 가르는 표현 하나만 바꾸고, 정답도 규칙대로 바꿈)
  C1 "A → B" 한방향 문장에 "양방향"을 넣음 → 방향 양방향 ("~방향"이 이미 있는 문장은 모순이라 제외)
  C2 "N차로 …" 통제를 "전면통제"로 바꿈 → 통제 종류 전면
  C3 "양방향" 단어를 지움 (A → B가 있을 때) → 방향 한방향
제한: 원본당 겉모양 최대 3개 + 대조 최대 2개, 중복 문장 제거, 정답 지명은 반드시 변형 문장에 그대로 있어야 함.
각 변형은 원본 acc_id를 달아 교차 검증에서 원본과 같은 쪽에만 쓰인다.

  tune/.venv/bin/python tune/rule_augment.py   # tune/data/rule_augmented.json
"""
import copy
import json
import random
import re

from common import HERE

SEED = 0
MAX_SURFACE, MAX_CONTRAST = 3, 2
ARROW = r'\s*(?:→|->)\s*'


def flat(t):
    return re.sub(r'\s+', '', t or '')


def pools(items):
    """실제 구간 묶음 (도로, 시작, 끝): 구간이 하나이고 세 값이 모두 있는 정답에서"""
    segs = set()
    for it in items:
        if len(it['answer']) == 1:
            x = it['answer'][0]
            if x['road'] and x['start'] and x['end'] and not re.search(r'[()~∼→]', x['start'] + x['end']):
                segs.add((x['road'], x['start'], x['end']))
    return sorted(segs)


def ok(text, answer):
    return all(not s[f] or flat(s[f]) in flat(text) for s in answer for f in ('road', 'start', 'end', 'point'))


def swap_names(it, segs, rnd):
    """S1: 원문의 도로·시작·끝을 다른 실제 구간으로 통째로 교체 ("~방향" 표현은 원래 도로에 묶여 있어 그런 문장은 제외)"""
    if len(it['answer']) != 1 or '방향' in it['text']:
        return None
    x = it['answer'][0]
    if not (x['road'] and x['start'] and x['end'] and all(v in it['text'] for v in (x['road'], x['start'], x['end']))):
        return None
    road, start, end = rnd.choice([g for g in segs if g[0] != x['road']])
    text = it['text']
    for old, new in sorted(((x['road'], road), (x['start'], start), (x['end'], end)), key=lambda p: -len(p[0])):
        text = text.replace(old, '\0' + new + '\0')
    return text.replace('\0', ''), [{**x, 'road': road, 'start': start, 'end': end}]


def surface(it, segs, rnd):
    out = []
    r = swap_names(it, segs, rnd)
    if r:
        out.append(('S1', *r))
    t = re.sub(r'\d{1,2}:\d{2}', lambda m: f'{rnd.randint(0, 23):02d}:{rnd.choice(["00", "30"])}', it['text'])
    t = re.sub(r'(\d{1,2})\.(\d{1,2})\.', lambda m: f'{rnd.randint(1, 12)}.{rnd.randint(1, 28)}.', t)
    if t != it['text']:
        out.append(('S2', t, it['answer']))
    t = re.sub(r'(\d)(\s*차로)', lambda m: f'{rnd.randint(1, 6)}{m.group(2)}', it['text'])
    if t != it['text']:
        out.append(('S3', t, it['answer']))
    t = re.sub(r'→', '->', it['text']) if '→' in it['text'] else it['text'].replace('->', '→')
    t = re.sub(r'(\S)\(', r'\1 (', t)
    if t != it['text']:
        out.append(('S4', t, it['answer']))
    return out


def contrast(it):
    out, t, ans = [], it['text'], it['answer']
    if len(ans) != 1:
        return out
    s = ans[0]
    has_arrow = s['start'] and s['end'] and re.search(re.escape(s['start']) + ARROW + re.escape(s['end']), t)
    if has_arrow and '양방향' not in t and '방향' not in t and s['direction'] == '한방향':
        m = re.search(re.escape(s['end']) + r'\s*\)?', t)
        out.append(('C1', t[:m.end()] + ' 양방향' + t[m.end():], [{**s, 'direction': '양방향'}]))
    if has_arrow and '양방향' in t and s['direction'] == '양방향':
        out.append(('C3', re.sub(r'\s*양방향', '', t, count=1), [{**s, 'direction': '한방향'}]))
    m = re.search(r'(하위\s*)?\d+\s*개?\s*차로( 통제)?', t)
    if m and s['closure'] == '차로' and '지하차도' not in t and '전차로' not in t:
        rest = t[m.end():]
        out.append(('C2', t[:m.start()] + '전면통제' + (' ' if rest and not rest.startswith(' ') else '') + rest, [{**s, 'closure': '전면'}]))
    return out


def main():
    items = [x for k in ('train', 'valid', 'test') for x in json.load(open(HERE / 'data' / f'{k}.json'))]
    segs = pools(items)
    rnd = random.Random(SEED)
    out, seen, rejected = [], {flat(it['text']) for it in items}, 0
    for it in items:
        if not it['answer']:
            continue
        cands = surface(it, segs, rnd)[:MAX_SURFACE] + contrast(it)[:MAX_CONTRAST]
        for rule, text, ans in cands:
            if flat(text) in seen or not ok(text, ans):
                rejected += 1
                continue
            seen.add(flat(text))
            out.append({'source': it['acc_id'], 'rule': rule, 'text': text, 'answer': ans})
    json.dump(out, open(HERE / 'data' / 'rule_augmented.json', 'w'), ensure_ascii=False, indent=1)
    from collections import Counter
    print(f'변형 {len(out)}개 (탈락 {rejected}) | 규칙별 {dict(Counter(o["rule"] for o in out))} | 원본 {len({o["source"] for o in out})}건')


if __name__ == '__main__':
    main()
