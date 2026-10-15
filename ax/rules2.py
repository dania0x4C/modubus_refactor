"""넓힌 정형 규칙 (실험): 정해진 두 틀(extract.TEMPLATES) 밖의 "본 적 있는 형식"을 규칙으로 읽는다.
틀에 꼭 맞지 않으면 None을 돌려주고 다음 단계(모델)에 넘긴다. 애매하면 읽지 않는 것이 원칙.

  R1 "[분류] 도로 X 방향 A→B 구간 (N차로) …"     → 한방향, N차로가 있으면 차로 아니면 불명
  R2 "[사고] 도로 A 에서 B 방향 N차로 …"          → A→B 구간, 한방향, 차로 (공식 좌표 근거, decision-log 참고)
  R3 "도로 (X방향) (A → B) 뒤에 붙는 말"           → 한방향(문장에 "양방향"이 있으면 양방향)
       통제 종류: "전면"(지하차도·고가 문장 제외) → 전면 / "N차로"·"하위차로"·"전차로"(지하차도 진행방향) → 차로 / 그 밖 → 불명
  "/"로 이어진 두 번째 구간: "도로 A → B …"도 같은 방식으로 읽는다
"""
import re

ARROW = r'\s*(?:→|->)\s*'
NAME = r'[^\s()→>/]+(?:\s[^\s()→>/]+)?'
LANE = re.compile(r'(\d[\d,\s]*\s*차로|하위\s*\d*\s*개?\s*차로|전차로)')


def _seg(road, a, b, direction, closure):
    return {'road': road, 'start': a, 'end': b, 'point': None, 'direction': direction, 'closure': closure}


def _closure(rest, text):
    if '전면' in rest and not re.search(r'지하차도|고가', text):
        return '전면'
    if LANE.search(rest):
        return '차로'
    return '불명'


def parse(text):
    t = re.sub(r'\s+', ' ', (text or '').replace('\r', ' ')).strip()
    m = re.match(r'^\[(공사|사고|고장|기타)\] (\S+) (\S+) ?방향 (.+?)' + ARROW + r'(.+?) 구간 ?(\d+차로)?', t)
    if m:
        return [_seg(m[2], m[4].strip(), m[5].strip(), '한방향', '차로' if m[6] else '불명')]
    m = re.match(r'^\[(사고|고장)\] (\S+) (.+?) ?에서 (.+?) 방향 (\d+차로)', t)
    if m:
        return [_seg(m[2], m[3].strip(), m[4].strip(), '한방향', '차로')]
    m = re.match(r'^(\S+?)(?: ?\S+방향)? ?\( ?(.+?)' + ARROW + r'(.+?) ?\)(?!\))(.*)$', t)
    if not m or '(' in m[2] or m[3].count('(') != m[3].count(')'):
        return None
    road, a, b, rest = m[1], m[2].strip(), m[3].strip(), m[4]
    direction = '양방향' if '양방향' in t else '한방향'
    parts = rest.split(' / ')
    segs = [_seg(road, a, b, direction, _closure(parts[0], t))]
    for p in parts[1:]:
        m2 = re.match(r'^(\S+) (' + NAME + ')' + ARROW + r'(\S+)\s(.*)$', p.strip())   # 끝 지명은 한 단어 (뒤의 "하위2개차로"를 삼키지 않게)
        if not m2:
            return None
        segs.append(_seg(m2[1], m2[2].strip(), m2[3].strip(), direction, _closure(m2[4], t)))
    if any(',' in s['end'] for s in segs):   # "신반포로 잠원IC방면, 논현역 사거리 …" 같은 깨진 괄호는 읽지 않는다
        return None
    return segs
