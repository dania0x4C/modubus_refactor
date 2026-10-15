"""학습용 변형 문장 만들기 (Opus). 비정형 원문 하나마다 지명·도로·시각만 바꾼 변형을 만든다.
- 변형은 학습에만 쓴다. 각 변형은 원본 acc_id를 달고 있어, 원본이 시험 조각에 들어가면 그 변형도 학습에서 빠진다.
- 검증: 정답의 지명·도로가 변형 문장에 그대로 들어 있어야 하고, 방향·통제 종류는 원본 정답과 같아야 한다(판단 기준 유지).

  python tune/augment.py      # tune/data/augmented.json (캐시: 원본별)
"""
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import anthropic  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from config import ROOT, env  # noqa: E402
from extract import Segment, template_extract  # noqa: E402

MODEL = 'claude-opus-5-5'
N = 4
CACHE = HERE / 'data' / 'aug_cache'
SYSTEM = f"""서울시 도로 통제 원문과 그 정답(구간 목록)을 받는다. 학습 데이터용 변형을 {N}개 만든다.
- 문장 형식·말투·기호·띄어쓰기 습관은 원문 그대로 두고, 도로 이름·지명·날짜·시각·차로 수만 서울에 실제 있는 다른 것으로 바꾼다.
- 정답도 같이 바꾼다. 지명은 변형 문장에 쓴 표현 그대로 넣는다.
- 방향(한방향/양방향/불명)과 통제 종류(전면/차로/불명), 구간 수는 원본 정답과 같게 유지한다. 판단 기준을 바꾸지 않는다.
- 정답에 없는 칸은 원본처럼 비운다."""


class Variant(BaseModel):
    text: str
    segments: list[Segment]


class Variants(BaseModel):
    variants: list[Variant]


def flat(t):
    return re.sub(r'\s+', '', t or '')


def valid(v, answer):
    segs = [s.model_dump() for s in v.segments]
    if len(segs) != len(answer):
        return False
    for s, a in zip(segs, answer):
        if s['direction'] != a['direction'] or s['closure'] != a['closure']:
            return False
        for f in ('road', 'start', 'end', 'point'):
            if bool(s[f]) != bool(a[f]) or (s[f] and flat(s[f]) not in flat(v.text)):
                return False
    return True


def main():
    items = [x for k in ('train', 'valid', 'test') for x in json.load(open(HERE / 'data' / f'{k}.json'))]
    client = anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'), timeout=120, max_retries=1)
    CACHE.mkdir(parents=True, exist_ok=True)
    out, calls, rejected, missing, api_ok = [], 0, 0, 0, True
    for it in items:
        if template_extract(it['text'])[0] or not it['answer']:
            continue  # 정형 문장은 규칙이 100%라 늘리지 않는다. 통제가 아닌 문장도 제외
        p = CACHE / (hashlib.sha1(it['text'].encode()).hexdigest()[:16] + '.json')
        if p.exists():
            vs = Variants.model_validate_json(p.read_text())
        elif not api_ok:
            missing += 1
            continue
        else:
            user = f"원문: {it['text']}\n\n정답: {json.dumps(it['answer'], ensure_ascii=False)}"
            try:
                res = client.messages.parse(model=MODEL, max_tokens=4000, system=SYSTEM,
                                            messages=[{'role': 'user', 'content': user}], output_format=Variants)
            except anthropic.APIError as e:   # 크레딧 부족 등: 더 부르지 않고 저장된 것만 쓴다
                print('API 오류로 새 생성 중단:', str(e)[:120])
                api_ok, missing = False, missing + 1
                continue
            vs = res.parsed_output
            p.write_text(vs.model_dump_json())
            calls += 1
        for v in vs.variants:
            if valid(v, it['answer']):
                out.append({'source': it['acc_id'], 'text': v.text,
                            'answer': [{k: x for k, x in s.model_dump().items() if k != 'time_text'} for s in v.segments]})
            else:
                rejected += 1
    json.dump(out, open(HERE / 'data' / 'augmented.json', 'w'), ensure_ascii=False, indent=1)
    print(f'변형 {len(out)}개 (검증 탈락 {rejected}) | 원본 {len({o["source"] for o in out})}건 | Opus 새 호출 {calls} | 생성 못 한 원본 {missing}')


if __name__ == '__main__':
    main()
