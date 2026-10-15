"""캐글에 올릴 데이터셋 만들기: 정답 140건(조각 번호·형식 포함) + 변형 문장 + tunelib.py.
tunelib의 채점·보정이 로컬 코드와 같은 결과를 내는지 튜닝 전 시험 결과로 확인한다.

  tune/.venv/bin/python tune/make_kaggle.py
"""
import json

from common import HERE, parse as parse_local, score as score_local
from cv import folds
from formats import HOLDOUT, format_of
from postfix import postprocess_dicts

DS = HERE / 'kaggle' / 'dataset'


def main():
    items = []
    for k, f in enumerate(folds()):
        for it in f:
            items.append({'acc_id': it['acc_id'], 'text': it['text'], 'answer': [{x: s[x] for x in ('road', 'start', 'end', 'point', 'direction', 'closure')} for s in it['answer']],
                          'template': it['template'], 'fold': k, 'format': format_of(it['text'])})
    json.dump({'items': items, 'holdout': HOLDOUT}, open(DS / 'items.json', 'w'), ensure_ascii=False, indent=1)
    for name in ('augmented', 'rule_augmented'):
        json.dump(json.load(open(HERE / 'data' / f'{name}.json')), open(DS / f'{name}.json', 'w'), ensure_ascii=False, indent=1)

    # tunelib이 로컬과 같은지: 튜닝 전 시험 출력으로 비교
    import sys
    sys.path.insert(0, str(DS))
    import tunelib
    for m in ('qwen3-4b', 'kanana-2-3b'):
        rows = json.load(open(HERE / 'out' / f'zeroshot-{m}.json'))['rows']
        text = {it['acc_id']: it['text'] for it in items}
        for r in rows:
            assert tunelib.parse(r['raw']) == parse_local(r['raw'])
            p = r['pred']
            if p is not None:
                assert tunelib.postprocess(p, text[r['acc_id']]) == postprocess_dicts(p, text[r['acc_id']]), r['acc_id']
        a = score_local([{**r, 'pred': r['pred_fixed']} for r in rows])
        b = tunelib.score([{**r, 'pred': r['pred_fixed']} for r in rows])
        assert a['전체'].split()[0] == f'{b["전체"][0]}/{b["전체"][1]}', (a, b)
    print('데이터셋:', len(items), '건 | 형식 빼기 묶음', {k: sum(it['format'] in v for it in items) for k, v in HOLDOUT.items()}, '| tunelib 로컬과 일치')


if __name__ == '__main__':
    main()
