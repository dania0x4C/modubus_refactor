"""통제 원문 → 구간 목록.
- ai_extract: Claude(구조화 출력)가 원문에 있는 말만 정해진 틀로 옮긴다. 좌표·경로는 만들지 않는다.
- rule_extract: 비교용 규칙(정규식) 파서. AI가 얼마나 더 잡는지 재는 기준선.
"""
import datetime
import hashlib
import json
import re
import time
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel, Field

from config import ANTHROPIC_MODEL, AI_DAILY_REQUEST_LIMIT, CACHE, ROOT, env

EXAMPLES_FILE = ROOT / 'eval' / 'examples.json'  # 평가 게이트를 통과해 채택된 해석 예시 (improve.py가 관리)


class Segment(BaseModel):
    road: str = Field(description='통제되는 도로 이름 (원문 그대로)')
    start: Optional[str] = Field(description='구간 시작 지명 (원문 그대로). 지점 하나면 null')
    end: Optional[str] = Field(description='구간 끝 지명 (원문 그대로). 지점 하나면 null')
    point: Optional[str] = Field(description='구간이 아니라 지점 하나일 때 그 지명. 구간이면 null')
    direction: Literal['양방향', '한방향', '불명']
    closure: Literal['전면', '차로', '불명']
    time_text: Optional[str] = Field(description='이 구간의 시간 표현 (원문 그대로)')


class Extraction(BaseModel):
    segments: list[Segment]


SYSTEM = """서울시 도로 통제 원문을 구간 목록으로 정리한다.
- 원문에 있는 말만 옮긴다. 지명·도로명을 고치거나 추측해서 채우지 않는다. 없으면 null.
- "A → B"는 한방향, "A~B" 또는 "양방향"이 쓰여 있으면 양방향, 알 수 없으면 불명.
- 같은 구간을 다른 말로 다시 쓴 줄은 한 구간으로 합친다. 도로가 다르면 구간을 나눈다.
- 차로 일부만 막으면 closure=차로, 전체를 막으면 전면."""

_client = None


def load_examples(include_inactive=False):
    """채택된 해석 예시. 재검증에서 꺼진 것(active=false)은 기본으로 빼고 읽는다"""
    ex = json.loads(EXAMPLES_FILE.read_text()) if EXAMPLES_FILE.exists() else []
    return ex if include_inactive else [e for e in ex if e.get('active', True)]


def system_prompt(examples=None):
    """기본 지침 + 채택된 해석 예시"""
    ex = load_examples() if examples is None else examples
    if not ex:
        return SYSTEM
    lines = [SYSTEM, '', '예시 (실제로 틀렸다가 검증을 거쳐 채택된 해석):']
    for e in ex:
        lines.append(f"원문: {e['text']}")
        lines.append('정리: ' + json.dumps({'segments': e['segments']}, ensure_ascii=False))
    return '\n'.join(lines)


def _count_today():
    """하루 AI 호출 한도 (AI_DAILY_REQUEST_LIMIT)"""
    f = CACHE / 'ai_daily.json'
    today = datetime.date.today().isoformat()
    d = json.loads(f.read_text()) if f.exists() else {}
    n = d.get(today, 0)
    if n >= AI_DAILY_REQUEST_LIMIT:
        raise RuntimeError(f'오늘 AI 호출 한도({AI_DAILY_REQUEST_LIMIT}회) 초과')
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({today: n + 1}))


def _cache_path(text, system=None):
    return CACHE / 'ai' / (hashlib.sha1((ANTHROPIC_MODEL + (system or system_prompt()) + text).encode()).hexdigest()[:16] + '.json')


def ai_extract(text, raw=False, examples=None):
    """(segments, usage). 같은 원문·같은 프롬프트는 캐시해서 다시 부르지 않는다 (그때 usage=None).
    raw=True면 보정(postprocess) 전 AI 출력 그대로 (평가용). examples: 채택 전 후보 예시로 시험할 때."""
    global _client
    system = system_prompt(examples)
    path = _cache_path(text, system)
    if path.exists():
        c = json.loads(path.read_text())
        segs = [Segment(**s) for s in c['segments']]
        return (segs if raw else postprocess(segs, text)), None
    _count_today()
    _client = _client or anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'), timeout=60, max_retries=1)
    t = time.time()
    res = _client.messages.parse(model=ANTHROPIC_MODEL, max_tokens=1024, system=system,
                                 messages=[{'role': 'user', 'content': text}], output_format=Extraction)
    usage = {'input': res.usage.input_tokens, 'output': res.usage.output_tokens, 'sec': round(time.time() - t, 2)}
    segs = res.parsed_output.segments
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'segments': [s.model_dump() for s in segs], 'usage': usage, 'model': ANTHROPIC_MODEL}, ensure_ascii=False))
    return (segs if raw else postprocess(segs, text)), usage


def ai_cached(text):
    """이 원문의 AI 해석이 캐시에 있는가 (API를 부르지 않고 비교할 때)"""
    return _cache_path(text).exists()


def extract(text):
    """규칙 우선 해석: 정형 틀 → 넓힌 규칙(rules2) → AI. (segments, usage, source)
    source: '정형 틀: …' / '넓힌 규칙' / 'AI'. 규칙은 틀에 꼭 맞을 때만 읽고, 애매하면 AI에 넘긴다.
    근거: 정답 140건에서 정형 틀 100%(84건), 넓힌 규칙 36/37, 처음 보는 시험지에서 넓힌 규칙 9/11 (decision-log 13)"""
    from rules2 import parse
    name, segs = template_extract(text)
    if name:
        return postprocess(segs, text), None, f'정형 틀: {name}'
    r = parse(text)
    if r is not None:
        return postprocess([Segment(**s, time_text=None) for s in r], text), None, '넓힌 규칙'
    try:
        segs, usage = ai_extract(text)
    except (anthropic.APIError, RuntimeError) as e:   # 크레딧 부족·하루 한도·네트워크: 분석 전체를 멈추지 않는다
        return [], None, f'AI 실패: {str(e)[:120]}'
    return segs, usage, 'AI'


def cached_usage(text):
    p = _cache_path(text)
    return json.loads(p.read_text())['usage'] if p.exists() else None


def postprocess(segs, text=''):
    """AI가 자주 틀린 형태를 코드로 보정. 원문 기호로 정해지는 것은 AI 판단보다 코드가 우선한다.
    - 지점형 통제에서 지점을 비움 (평가 8건)
    - "시작 → 끝"만 있고 "양방향"이 없는데 양방향·불명으로 답함 (처음 보는 31건 중 7건)"""
    segs = [s.model_copy() for s in segs]
    t = (text or '').replace('\r', ' ')
    for s in segs:
        if not s.start and not s.end and not s.point:
            s.point = s.road
        if (s.direction != '한방향' and s.start and s.end and '양방향' not in t
                and re.search(re.escape(s.start) + r'\s*(→|->)\s*' + re.escape(s.end), t)):
            s.direction = '한방향'
    return segs


# ---- 대조 검사: 정형 틀 ----
# AI가 주 해석이고, 정형 틀은 원문 전체가 틀에 꼭 맞을 때만 의견을 내는 독립 검사다. 덮어쓰지 않는다.
# 틀은 지금까지 본 원문에서 나온 것일 뿐이므로, 틀에 안 맞으면 침묵한다 (형식 분포를 가정하지 않는다).
TEMPLATES = {
    # " 동일로 (동일로지하차도 → 장안중학교) 2차로 시설물보수", "강변북로 구리방향(노을공원 → 월드컵대교북단) 5차로 …"
    '도로(A → B) N차로': re.compile(r'^(?P<road>[^\s(]+)(?:\s*(?P<toward>[^\s(]+)\s?방향)?\s*\(\s*(?P<a>.+?)\s*→\s*(?P<b>.+?)\s*\)'
                               r'\s*(?:진입로\s*)?\d+차로\s*[^\s()]+$'),
    # "[공사] 동부간선로 의정부 방향 월계1교→녹천교 구간 시설물보수"
    '[분류] 도로 X방향 A→B 구간': re.compile(r'^\[[^\]]+\]\s*(?P<road>\S+)\s+(?P<toward>.+?)\s*방향\s+(?P<a>.+?)\s*→\s*(?P<b>.+?)\s*구간\s*\S+$'),
}


def template_extract(text):
    """(틀 이름, [Segment]) 또는 (None, []). 원문 전체가 틀과 꼭 맞을 때만"""
    t = re.sub(r'\s+', ' ', (text or '').replace('\r', ' ')).strip()
    for name, pat in TEMPLATES.items():
        m = pat.match(t)
        if m:
            closure = '차로' if '차로' in name else '불명'  # 두 번째 틀은 차로 정보가 없다 → 비교하지 않음
            return name, [Segment(road=m['road'], start=m['a'], end=m['b'], point=None, direction='한방향', closure=closure, time_text=None)]
    return None, []


def _same(a, b):
    a, b = re.sub(r'(교차로|\s)', '', a or ''), re.sub(r'(교차로|\s)', '', b or '')
    return a == b


def crosscheck(text, ai_segs, raw_segs=None):
    """AI 해석과 정형 틀을 필드별로 대조. 어느 쪽도 덮어쓰지 않고 결과만 돌려준다.
    code_fixed: postprocess가 원문 기호로 고친 필드 (AI 원래 답 → 고친 값). 무엇을 AI가 틀리는지 기록으로 쌓는다."""
    name, tsegs = template_extract(text)
    out = {'template': name, 'disagree': [], 'code_fixed': []}
    for raw, fixed in zip(raw_segs or [], ai_segs):
        for f in ('point', 'direction'):
            if getattr(raw, f) != getattr(fixed, f):
                out['code_fixed'].append({'road': fixed.road, 'field': f, 'ai': getattr(raw, f), 'fixed': getattr(fixed, f)})
    if not name:
        return out
    if len(ai_segs) != len(tsegs):
        out['disagree'].append({'field': '구간 수', 'ai': len(ai_segs), 'rule': len(tsegs)})
    for ts in tsegs:
        g = next((s for s in ai_segs if _same(s.road, ts.road)), None)
        if g is None:
            out['disagree'].append({'field': 'road', 'ai': [s.road for s in ai_segs], 'rule': ts.road})
            continue
        for f in ('start', 'end', 'direction', 'closure'):
            a, r = getattr(g, f), getattr(ts, f)
            if f == 'closure' and r == '불명':
                continue
            if not (_same(a, r) if f in ('start', 'end') else a == r):
                out['disagree'].append({'road': ts.road, 'field': f, 'ai': a, 'rule': r})
    return out


# ---- 비교 기준선: 규칙 파서 ----
ROAD = r'[가-힣0-9]+(?:대로|로|길)(?:\d+길)?'
PLACE = r'[가-힣0-9]+(?:\s?[가-힣0-9]+)?'


def rule_extract(text):
    t = text.replace('\r', ' ').replace('\n', ' ')
    direction = '양방향' if '양방향' in t else ('한방향' if '→' in t else '불명')
    closure = '차로' if '차로' in t else ('전면' if '전면' in t else '불명')
    segs = []
    # "도로 (A → B)" / "도로 A~B" / "도로 A → B"
    for m in re.finditer(rf'({ROAD})\s*\(?\s*({PLACE})\s*(→|~|<->)\s*({PLACE})', t):
        d = '한방향' if m.group(3) == '→' and '양방향' not in t else direction
        segs.append(Segment(road=m.group(1), start=m.group(2).strip(), end=m.group(4).strip(), point=None,
                            direction=d, closure=closure, time_text=None))
    if not segs:
        m = re.search(r'장소\s*:\s*([^\r\n-]+?)\s*(?:-|$)', t)
        if m:
            place = m.group(1).strip()
            road = re.search(ROAD, place)
            segs.append(Segment(road=road.group(0) if road else place, start=None, end=None, point=place,
                                direction=direction, closure=closure, time_text=None))
    # 같은 도로·같은 끝점 중복 제거
    seen, out = set(), []
    for s in segs:
        k = (s.road, s.start, s.end, s.point)
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out
