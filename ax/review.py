"""위치를 찾은 뒤의 검사들. 모두 등급을 내리거나 정보를 보태기만 하고, 올리지는 않는다.

  apply_crosscheck : AI 해석과 정형 틀이 다르면 확정 → 추정 (코드, AI 없음)
  ai_review        : 원문과 '찾은 결과'(도로망 이름·정류장 이름)를 Haiku가 대조. '틀림'이면 확정 → 추정.
                     AI는 등급을 올릴 수 없고 숨길(미특정) 수도 없다. AI가 틀려도 승객 안내가 사라지지 않게 하기 위해서다.
  ai_schedule      : 원문의 시간 표현(time_text) → 요일·시간대. 코드가 원문 숫자만 썼는지 검사하고, 못 믿으면 None(원문 그대로 안내).
"""
import hashlib
import json
import re
import time
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel, Field

from config import ANTHROPIC_MODEL, CACHE, env
from extract import _count_today

_client = None


def _client_():
    global _client
    _client = _client or anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'), timeout=60, max_retries=1)
    return _client


def _call(kind, system, content, fmt, max_tokens=1024):
    """구조화 출력 호출 + 캐시. (결과 dict, usage 또는 None)"""
    path = CACHE / kind / (hashlib.sha1((ANTHROPIC_MODEL + system + content).encode()).hexdigest()[:16] + '.json')
    if path.exists():
        return json.loads(path.read_text())['out'], None
    _count_today()
    t = time.time()
    res = _client_().messages.parse(model=ANTHROPIC_MODEL, max_tokens=max_tokens, system=system,
                                    messages=[{'role': 'user', 'content': content}], output_format=fmt)
    usage = {'input': res.usage.input_tokens, 'output': res.usage.output_tokens, 'sec': round(time.time() - t, 2)}
    out = res.parsed_output.model_dump()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'out': out, 'usage': usage, 'model': ANTHROPIC_MODEL}, ensure_ascii=False))
    return out, usage


def downgrade(s, why):
    if s['grade'] == '확정':
        s['grade'] = '추정'
    s['why'].append(why)


# ---------- AI·정형 틀 대조 ----------
def apply_crosscheck(loc, cc):
    """정형 틀과 AI 해석이 다르면 그 통제의 확정 구간을 추정으로 (어느 해석이 맞는지 코드는 모른다)"""
    if not cc['disagree']:
        return
    fields = ', '.join(sorted({d['field'] for d in cc['disagree']}))
    for s in loc['segments']:
        if s['links']:
            downgrade(s, f'AI 해석과 정형 틀이 다름: {fields}')


# ---------- AI 검수자 ----------
# 10/6 검증 1차: 이름만 보여 주자 정상 23건 중 4건을 '틀림'(오경보 17%). 4건 모두 카카오로 보면 같은 장소(7~110m)였고,
#   1건은 같은 구간을 다시 쓴 줄을 입력에서 빠뜨린 탓.
# 2차: 카카오 거리만 넣자 '검색 결과 없음'·'큰 건물 좌표 336m'를 틀린 근거로 씀, 구간이 여럿인 원문에서 다른 줄과 비교 (오경보 22%).
# 3차: 코드 근거를 판정해 주자 오경보 0/23, 대신 범위 오류 검출 15→8/15. 놓친 5건은 'AI가 1.6~2km 거리를 허용 범위로 봄'.
#   거리 판단은 AI 일이 아니다 → 같은 이름 장소가 600m 넘게 떨어지면 코드가 불일치로 판정
#   (정상 끝점 38개의 최대 거리 336m, 서울본부세관 건물 중심. 그 약 1.8배).
# 최종: 끝점마다 코드 판정(확인됨 / 불일치 / 약함·근거 없음). 불일치는 코드가 등급을 내리고,
#   모두 확인됨이면 AI를 부르지 않는다. AI는 코드가 결론 못 낸 구간(약함·근거 없음·지점형)만 판단한다.
class Review(BaseModel):
    verdict: Literal['맞음', '틀림', '모름']
    reason: str = Field(description='근거 한두 문장. 틀림이면 원문의 어느 말과 찾은 결과의 어느 이름이 어긋나는지')


REVIEW_SYSTEM = """서울시 도로 통제 원문과, 프로그램이 도로망에서 찾은 통제 구간 하나를 대조한다.
찾은 결과(도로, 끝 교차로, 그 구간 위 버스 정류장)가 원문이 말하는 그 구간의 장소·범위와 같은지 판단한다.
- 원문에 구간이 여럿이면 '검수할 구간'만 본다. 다른 구간과 비교하지 않는다.
- 끝점마다 '코드 근거'가 있다. '확인됨'이면 같은 곳으로 받아들인다. '근거 없음'은 틀렸다는 뜻이 아니다 (지도 검색이 안 됐을 뿐).
- '같은 구간을 다시 쓴 줄'이 있으면 그 줄의 지명도 원문의 끝점으로 인정한다.
- 같은 곳으로 볼 근거가 있으면 '맞음'.
- 다른 장소·다른 도로·엉뚱한 범위라는 적극적 근거가 있으면 '틀림'
  (예: 교차로 이름이 원문과 전혀 다른 장소를 가리킴, 원문은 짧은 구간인데 정류장이 수 km에 걸침, 원문 지명이 아닌 동네 정류장만 나옴).
- 근거가 부족하면 '모름'. 추측으로 '틀림'이라고 하지 않는다."""

SURE_M = 150
FAR_M = 600


def endpoint_evidence(net, place, e, acc_pt):
    """원문 지명 → 찾은 교차로의 코드 근거. {'ok': bool, 'text': 설명}
    이름 일치(노드 이름으로 찾음) 또는 카카오에서 원문 지명을 따로 검색해 같은 이름 장소가 150m 안 (find_endpoint와 같은 검색어·좌표 → 캐시)"""
    import math
    import apis
    from config import KAKAO_RADIUS
    from locate import core
    from network import tm_to_wgs, wgs_to_tm
    if not place or e is None:
        return {'ok': False, 'far': False, 'text': '끝점 없음'}
    if e.get('how') == '노드 이름':
        return {'ok': True, 'far': False, 'text': f"확인됨: 교차로 이름 '{e['name']}'이 원문 지명을 포함"}
    q = core(place)
    best = None
    for doc in apis.kakao_keyword(place, *tm_to_wgs(*acc_pt), KAKAO_RADIUS):
        if q[:2] and q[:2] in core(doc['place_name']):
            d = math.dist(wgs_to_tm(doc['x'], doc['y']), net.nodes[e['node']]['pt'])
            if best is None or d < best[1]:
                best = (doc['place_name'], round(d))
    if best and best[1] <= SURE_M:
        return {'ok': True, 'far': False, 'text': f'확인됨: 지도 검색 {best[0]} → 이 교차로까지 {best[1]}m', 'm': best[1]}
    if best and best[1] > FAR_M:
        return {'ok': False, 'far': True, 'text': f'불일치: 원문 지명과 같은 이름 장소({best[0]})가 이 교차로에서 {best[1]}m', 'm': best[1]}
    if best:
        return {'ok': False, 'far': False, 'text': f'약함: 지도 검색 {best[0]} → 이 교차로까지 {best[1]}m', 'm': best[1]}
    return {'ok': False, 'far': False, 'text': '근거 없음 (지도 검색 결과 없음)'}


def review_input(net, text, s, acc_pt, all_segments=()):
    seg = s['segment']
    ends = s.get('endpoints') or []
    evid = [endpoint_evidence(net, p, e, acc_pt) for p, e in zip((seg['start'], seg['end']), ends)]
    found = {'도로망 도로': s.get('road') or seg['road'],
             '끝점': [None if e is None else {'원문 지명': p, '도로망 교차로': e['name'], '코드 근거': ev['text']}
                    for p, e, ev in zip((seg['start'], seg['end']), ends, evid)] if ends else None,
             '구간 길이(m)': s.get('length_m'), '지점형': s.get('kind') == '지점',
             '구간 위 정류장': [st['name'] for st in s.get('stops', []) if st['kind'] == '구간 위'][:15]}
    body = {'원문': text.strip(), '검수할 구간': {k: seg[k] for k in ('road', 'start', 'end', 'point', 'direction')}, '찾은 결과': found}
    others = [{k: o[k] for k in ('road', 'start', 'end', 'point')} for o in all_segments if o is not seg]
    if others:
        body['원문의 다른 구간(검수 대상 아님)'] = others
    same = [{k: m.get(k) for k in ('road', 'start', 'end', 'point')} for m in s.get('merged', [])]
    if same:
        body['같은 구간을 다시 쓴 줄'] = same
    return json.dumps(body, ensure_ascii=False), evid


def ai_review(net, text, s, acc_pt, all_segments=(), use_ai=True):
    """구간 하나 검수.
    1) 코드: 끝점 지명과 같은 이름 장소가 600m 넘게 떨어져 있으면 불일치 → 등급 내림 (AI와 무관)
    2) 끝점이 모두 코드로 확인되면 AI를 부르지 않는다 (AI가 '틀림'이라 해도 코드 근거가 우선이므로)
    3) 나머지(약함·근거 없음·지점형)만 AI가 원문과 이름을 대조. '틀림'이면 등급 내림 (올리거나 숨기지는 않음)"""
    content, evid = review_input(net, text, s, acc_pt, all_segments)
    before = s['grade']
    far = [ev for ev in evid if ev.get('far')]
    if far:
        downgrade(s, '코드 검사: ' + '; '.join(ev['text'] for ev in far))
    code_ok = bool(s.get('endpoints')) and all(ev['ok'] for ev in evid)
    if code_ok:
        return {'verdict': '코드 확인', 'reason': '끝점 모두 코드로 확인 (AI 호출 안 함)', 'code_far': False, 'ai_called': False,
                'applied': False, 'grade_changed': False, 'usage': None}
    if not use_ai:
        return {'verdict': '모름', 'reason': 'AI 검수 꺼짐', 'code_far': bool(far), 'ai_called': False,
                'applied': False, 'grade_changed': before != s['grade'], 'usage': None}
    try:
        out, usage = _call('ai_review', REVIEW_SYSTEM, content, Review, 512)
    except (anthropic.APIError, RuntimeError) as e:   # 크레딧 부족·한도: 등급은 그대로, 사람 확인 대상으로만 남긴다
        s['why'].append(f'사람 확인 필요(AI 검수 실패: {str(e)[:60]})')
        return {'verdict': '모름', 'reason': 'AI 검수 실패', 'code_far': bool(far), 'ai_called': False,
                'applied': False, 'grade_changed': before != s['grade'], 'usage': None}
    applied = out['verdict'] == '틀림'
    if applied:
        downgrade(s, f"AI 검수: {out['reason']}")
    elif out['verdict'] == '모름':
        # 코드도 AI도 결론을 못 냄: 등급은 그대로, 사람 확인 대상으로 사유에 남긴다 (새 데이터 검증에서 놓친 1건이 이 경우)
        s['why'].append(f"사람 확인 필요(AI 검수 모름): {out['reason']}")
    return {**out, 'code_far': bool(far), 'ai_called': True, 'applied': applied, 'grade_changed': before != s['grade'], 'usage': usage}


# ---------- 시간 표현 → 요일·시간대 ----------
DAYS = ['월', '화', '수', '목', '금', '토', '일', '공휴일']


class Slot(BaseModel):
    days: list[Literal['월', '화', '수', '목', '금', '토', '일', '공휴일']]
    start: str = Field(description='HH:MM')
    end: str = Field(description='HH:MM. 자정을 넘기면 그날 24:00까지와 다음 날 00:00부터로 나눈다')


class Schedule(BaseModel):
    whole_period: bool = Field(description='원문 시간이 통제 기간 전체(시작 일시~끝 일시)를 뜻하면 true, 요일·시간대가 따로 있으면 false')
    slots: list[Slot] = Field(description='whole_period=false일 때 통제되는 요일·시간대')


SCHEDULE_SYSTEM = """도로 통제 원문의 시간 표현을 요일·시간대 목록으로 바꾼다.
- 원문에 있는 시각만 쓴다. 자정을 넘는 구간을 날마다 나눌 때만 00:00, 24:00을 쓸 수 있다.
- '평일'은 월~금, '주말'은 토·일. 원문에 '공휴일'이 있으면 days에 '공휴일'을 넣는다.
- 날짜 범위 하나(예: 26.4.7 10:00~27.2.28 23:59)나 하루 중 시간대 하나(예: 08:30~15:30)처럼 요일 구분이 없으면:
  날짜가 들어 있으면 whole_period=true, 시각만 있으면 7개 요일 모두에 그 시간대."""


def _hhmm(s):
    m = re.fullmatch(r'(\d{1,2}):(\d{2})', s or '')
    return m and 0 <= int(m[1]) <= 24 and int(m[2]) < 60 and f'{int(m[1]):02d}:{m[2]}'


def check_schedule(text, sch):
    """원문에 없는 시각·요일을 지어내지 않았는지 (코드 검사). 문제 목록"""
    t = re.sub(r'\s', '', text)
    times = {f'{int(h):02d}:{m}' for h, m in re.findall(r'(\d{1,2}):(\d{2})', t)}
    problems = []
    if sch['whole_period']:
        return [] if sch['slots'] == [] else ['whole_period인데 시간대가 있음']
    if not sch['slots']:
        problems.append('시간대 없음')
    has_day_word = any(w in t for w in ('평일', '주말', '요일', '(토)', '(일)', '토요일', '일요일', '공휴일'))
    for sl in sch['slots']:
        a, b = _hhmm(sl['start']), _hhmm(sl['end'])
        if not a or not b or a >= b:
            problems.append(f"시각 형식·순서 이상: {sl['start']}~{sl['end']}")
            continue
        for x in (a, b):
            if x not in times and x not in ('00:00', '24:00'):
                problems.append(f'원문에 없는 시각 {x}')
        if '공휴일' in sl['days'] and '공휴일' not in t:
            problems.append('원문에 없는 공휴일')
        if not has_day_word and set(sl['days']) != set(DAYS[:7]):
            problems.append('요일 말이 없는데 일부 요일만')
    return problems


def ai_schedule(text, time_text):
    """time_text에 시각(HH:MM)이 있을 때만. {'schedule': dict|None, 'problems': [...]}
    (AI가 '2차로 시설물보수' 같은 말을 time_text에 넣기도 한다: 10/6 검증 13건 중 5건 → 그때는 부르지 않음)"""
    if not time_text or not re.search(r'\d{1,2}:\d{2}', time_text):
        return {'schedule': None, 'problems': []}
    try:
        out, usage = _call('ai_schedule', SCHEDULE_SYSTEM, json.dumps({'원문': text.strip(), '시간 표현': time_text}, ensure_ascii=False), Schedule)
    except (anthropic.APIError, RuntimeError) as e:   # 정리 못 하면 통제 기간 전체를 통제로 본다 (경고가 과한 쪽 = 안전한 쪽)
        return {'schedule': None, 'problems': [f'AI 실패: {str(e)[:60]}'], 'usage': None}
    problems = check_schedule(text, out)
    return {'schedule': None if problems or out['whole_period'] else out, 'raw': out, 'problems': problems, 'usage': usage}


def schedule_active(schedule, now_kst, holiday=False):
    """요일·시간대 안인가 (서버와 같은 규칙, 시험용). schedule=None이면 항상 True (기간만 따름)"""
    if not schedule:
        return True
    day = '공휴일' if holiday else DAYS[now_kst.weekday()]
    hm = now_kst.strftime('%H:%M')
    return any(day in sl['days'] and sl['start'] <= hm < sl['end'] for sl in schedule['slots'])
