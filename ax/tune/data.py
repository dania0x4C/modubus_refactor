"""튜닝 데이터 나누기: 정답 140건(eval/gold.json) → 학습 / 검증 / 시험.
- 같은 내용의 반복 공지(같은 정답)는 한 묶음으로 같은 쪽에 넣는다 (시험 문제가 학습에 새지 않게).
- 묶음 단위 무작위, 정형·비정형 비율을 유지한다. 시험은 마지막 평가 전까지 쓰지 않는다.

  python tune/data.py      # tune/data/{train,valid,test}.json
"""
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import ROOT  # noqa: E402
from extract import template_extract  # noqa: E402

OUT = Path(__file__).resolve().parent / 'data'
SEED = 0
TEST, VALID = 0.3, 0.15


def signature(answer):
    return tuple(sorted(tuple(str(s[f]) for f in ('road', 'start', 'end', 'point', 'direction', 'closure')) for s in answer)) or ('없음',)


def main():
    items = json.load(open(ROOT / 'eval' / 'gold.json'))['items']
    groups = defaultdict(list)
    for it in items:
        it['template'] = bool(template_extract(it['text'])[0])
        groups[signature(it['answer'])].append(it)
    out = {'train': [], 'valid': [], 'test': []}
    rnd = random.Random(SEED)
    for kind in (True, False):
        gs = [g for g in groups.values() if g[0]['template'] == kind]
        rnd.shuffle(gs)
        n = len(gs)
        cut_t, cut_v = round(n * TEST), round(n * (TEST + VALID))
        for i, g in enumerate(gs):
            out['test' if i < cut_t else 'valid' if i < cut_v else 'train'].extend(g)
    OUT.mkdir(exist_ok=True)
    for k, v in out.items():
        json.dump(v, open(OUT / f'{k}.json', 'w'), ensure_ascii=False, indent=1)
        print(f'{k}: {len(v)}건 (정형 {sum(x["template"] for x in v)}, 비정형 {sum(not x["template"] for x in v)})')
    print('묶음 수', len(groups))


if __name__ == '__main__':
    main()
