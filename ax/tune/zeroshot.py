"""튜닝 전 실력: 후보 모델에 정답 140건 전체를 그대로 풀게 한다(학습이 없어 데이터가 샐 걱정 없음). 모델 선택용.

  tune/.venv/bin/python tune/zeroshot.py [모델 이름 ...]
"""
import json
import sys
import time

from mlx_lm import generate, load

from common import HERE, MODELS, messages, parse, score
from postfix import postprocess_dicts

DATA = [x for k in ('train', 'valid', 'test') for x in json.load(open(HERE / 'data' / f'{k}.json'))]  # 학습 없는 시험이라 전체 사용


def run(name):
    model, tok = load(MODELS[name])
    rows, sec = [], []
    for it in DATA:
        prompt = tok.apply_chat_template(messages(it['text']), add_generation_prompt=True, tokenize=False)
        t = time.time()
        out = generate(model, tok, prompt=prompt, max_tokens=400, verbose=False)
        sec.append(time.time() - t)
        pred = parse(out)
        rows.append({'acc_id': it['acc_id'], 'answer': it['answer'], 'template': it['template'], 'raw': out, 'pred': pred,
                     'pred_fixed': postprocess_dicts(pred, it['text']) if pred is not None else None})
    res = {'모델': name, '그대로': score(rows),
           '코드 보정 후': score([{**r, 'pred': r['pred_fixed']} for r in rows]),
           '평균 시간(초)': round(sum(sec) / len(sec), 2)}
    (HERE / 'out').mkdir(exist_ok=True)
    json.dump({'summary': res, 'rows': rows}, open(HERE / 'out' / f'zeroshot-{name}.json', 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == '__main__':
    for n in sys.argv[1:] or MODELS:
        run(n)
