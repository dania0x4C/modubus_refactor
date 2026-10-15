"""캐글 실험 결과 정리 (최신 정답 eval/gold.json으로 다시 채점).
  tune/.venv/bin/python tune/analyze_results.py     # tune/out/results-summary.json
"""
import glob
import json
import math
import re
import sys
from collections import defaultdict

from common import HERE

sys.path.insert(0, str(HERE.parent))
from scoring import diff, same  # noqa: E402

GOLD = {x['acc_id']: x['answer'] for x in json.load(open(HERE.parent / 'eval' / 'gold.json'))['items']}
ITEMS = {x['acc_id']: x for x in json.load(open(HERE / 'kaggle' / 'dataset' / 'items.json'))['items']}
HAIKU = {x['acc_id']: x['haiku'] for x in json.load(open(HERE.parent / 'eval' / 'gold_candidates.json'))['items']}
ZERO = {x['acc_id']: x['pred_fixed'] for x in json.load(open(HERE / 'out' / 'zeroshot-qwen3-4b.json'))['rows']}
RES = HERE / 'kaggle' / 'out-full' / 'results'


def wilson(k, n, z=1.96):
    if not n:
        return (0, 0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0, c - h) * 100), round(min(1, c + h) * 100)


def ok(pred, i):
    return pred is not None and not diff(pred, [{k: v for k, v in s.items() if k != 'time_text'} for s in GOLD[i]])


def cls(preds, field, val):
    hit = tot = 0
    for i, p in preds.items():
        for a in GOLD[i]:
            if a[field] != val:
                continue
            tot += 1
            g = max(p or [], key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
            hit += bool(g and g[field] == val)
    return hit, tot


def summarize(preds):
    ids = list(preds)
    k = sum(ok(preds[i], i) for i in ids)
    nt = [i for i in ids if not ITEMS[i]['template']]
    kn = sum(ok(preds[i], i) for i in nt)
    return {'전체': [k, len(ids), wilson(k, len(ids))], '비정형': [kn, len(nt), wilson(kn, len(nt))],
            '전면': cls(preds, 'closure', '전면'), '양방향': cls(preds, 'direction', '양방향'),
            '형식 깨짐': sum(preds[i] is None for i in ids)}


def load(pattern):
    preds, train, infer = {}, [], []
    for f in sorted(glob.glob(str(RES / pattern))):
        r = json.load(open(f))
        train.append(r['train_sec'])
        infer.append(r['infer_sec'] or 0)
        for row in r['rows']:
            preds[row['acc_id']] = row['pred_fixed']
    return preds, train, infer


def line(name, s, extra=''):
    a, n, ci = s['전체']
    b, m, cj = s['비정형']
    print(f"{name:28s} 전체 {a}/{n} ({a * 100 / n:.0f}%, {ci[0]}~{ci[1]}) | 비정형 {b}/{m} ({b * 100 / m:.0f}%, {cj[0]}~{cj[1]}) "
          f"| 전면 {s['전면'][0]}/{s['전면'][1]} | 양방향 {s['양방향'][0]}/{s['양방향'][1]} | 깨짐 {s['형식 깨짐']} {extra}")


def main():
    out = {}
    print('== 5조각 교차 검증 (140건, 학습에 안 쓴 문장)')
    for name, preds in (('Qwen 튜닝 전 (지시문+보정)', ZERO), ('Haiku + 보정 (서비스)', {i: HAIKU[i] for i in ITEMS})):
        out[name] = summarize(preds)
        line(name, out[name])
    for m in ('qwen3-4b', 'kanana-2-3b'):
        for aug in ('both', 'opus', 'rule', 'none'):
            preds, tr, inf = load(f'cv-{m}-{aug}-f*.json')
            if len(preds) < 140:
                continue
            key = f'{m} 튜닝 후 변형={aug}'
            out[key] = {**summarize(preds), '학습 분(조각 평균)': round(sum(tr) / len(tr) / 60, 1), '추론 초/건': round(sum(inf) / len(inf), 2)}
            line(key, out[key], f"| 학습 {out[key]['학습 분(조각 평균)']}분 | {out[key]['추론 초/건']}초/건")

    print('\n== 형식 빼고 시험 (그 형식을 학습에서 통째로 뺌)')
    for g in ('행사류', '공사 안내 변형형', '도시고속도로 상황형'):
        for m in ('qwen3-4b', 'kanana-2-3b'):
            preds, _, _ = load(f'ho-{m}-both-{g}.json')
            ids = list(preds)
            cv, _, _ = load(f'cv-{m}-both-f*.json')
            k, kc, kh, kz = (sum(ok(p.get(i), i) for i in ids) for p in (preds, cv, HAIKU, ZERO))
            out[f'형식 빼기 {g} {m}'] = {'형식 뺌': [k, len(ids)], '교차 검증(같은 문장)': [kc, len(ids)], 'Haiku': [kh, len(ids)], '튜닝 전': [kz, len(ids)]}
            print(f'{g:14s} {m:12s} 형식 뺌 {k}/{len(ids)} | 같은 문장 교차 검증 {kc}/{len(ids)} | Haiku {kh}/{len(ids)} | 튜닝 전 {kz}/{len(ids)}')

    print('\n== 형식별 (교차 검증, 변형=both)')
    q, _, _ = load('cv-qwen3-4b-both-f*.json')
    kk, _, _ = load('cv-kanana-2-3b-both-f*.json')
    by = defaultdict(list)
    for i in ITEMS:
        by[ITEMS[i]['format']].append(i)
    for f, ids in sorted(by.items(), key=lambda x: -len(x[1])):
        print(f"{f:14s} {len(ids):3d}건 | Qwen {sum(ok(q[i], i) for i in ids)} | Kanana {sum(ok(kk[i], i) for i in ids)} | Haiku {sum(ok(HAIKU[i], i) for i in ids)} | 튜닝 전 {sum(ok(ZERO[i], i) for i in ids)}")
    json.dump(out, open(HERE / 'out' / 'results-summary.json', 'w'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
