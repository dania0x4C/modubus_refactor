"""문장 형식 분류 (형식 단위로 빼고 시험하기용). 겉모양 기준이며 정답과 무관하다."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from extract import TEMPLATES  # noqa: E402

ORDER = ['공사 안내형', '공사 안내 변형형', '도시고속도로 상황형', '행사 통제형', '행진형', '공고문형', '버스 우회 안내형', '기타']
# 형식 단위로 빼고 시험할 때의 큰 묶음 (작은 형식은 합쳐야 시험 표본이 생긴다). 공사 안내형은 규칙이 100%라 빼지 않는다
HOLDOUT = {'행사류': ('행사 통제형', '행진형', '공고문형', '버스 우회 안내형'),
           '공사 안내 변형형': ('공사 안내 변형형',),
           '도시고속도로 상황형': ('도시고속도로 상황형',)}


def format_of(text):
    t = re.sub(r'\s+', ' ', (text or '').replace('\r', ' ')).strip()
    if TEMPLATES['도로(A → B) N차로'].match(t):
        return '공사 안내형'          # "동일로 (A → B) 2차로 시설물보수"
    if TEMPLATES['[분류] 도로 X방향 A→B 구간'].match(t) or re.match(r'^\[(공사|사고|고장|기타)\]', t):
        return '도시고속도로 상황형'   # "[공사] 동부간선로 의정부 방향 A→B 구간 …"
    if re.search(r'버스\s*임시\s*우회|임시 무정차', t) and not re.match(r'^\[', t):
        return '버스 우회 안내형'      # "삼각지 고가차도 공사_버스임시우회 안내…"
    if '행진' in t or re.match(r'^\d{1,2}:\d{2}\s*[∼~]', t):
        return '행진형'               # "12:00∼16:00 종로구 … ※행진: …"
    if re.search(r'-\s*일시\s*:|-\s*장소\s*:', t):
        return '공고문형'             # "[행사/통제]… -일시 : … -장소 : …"
    if re.match(r'^\[[^\]]*(통제|마라톤|행사)[^\]]*\]', t) or '차 없는 거리' in t or '축제' in t:
        return '행사 통제형'           # "[제23회 국제평화마라톤/통제] …", "[통제] 청계천로 차 없는 거리"
    if re.match(r'^\S+\s*(?:\S+\s?방향)?\s*\(\s*[^)]*(?:→|->)', t):
        return '공사 안내 변형형'      # "도림로 (A → B) 시설물보수 3차로", "동일로 (A → B) 지하차도 옆 2차로 …"
    return '기타'
