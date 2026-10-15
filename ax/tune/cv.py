"""5조각 교차 검증 QLoRA: 조각마다 나머지 4조각(+ 그 원본에서 나온 변형)으로 학습하고, 남긴 조각으로 시험한다.
140건 전부가 한 번씩 시험 문제가 된다. 같은 내용의 반복 공지는 한 묶음으로 같은 조각에 넣는다.

  tune/.venv/bin/python tune/cv.py qwen3-4b [--aug opus|rule|both|none] [--folds 0,1] [--iters 300]
결과: tune/out/cv-<모델>-<aug>.json (조각별 예측, 요약, 학습 시간). 학습 로그는 runs/.../train.log에 실시간 기록
"""
import argparse
import json
import random
import subprocess
import sys
import time
from collections import defaultdict

from common import HERE, MODELS, messages, parse, score, target
from data import signature
from postfix import postprocess_dicts

K = 5
SEED = 0
LORA = {'num-layers': 16, 'batch-size': 4, 'learning-rate': 1e-4, 'max-seq-length': 1024, 'steps-per-eval': 50}


def folds():
    items = [x for k in ('train', 'valid', 'test') for x in json.load(open(HERE / 'data' / f'{k}.json'))]
    groups = defaultdict(list)
    for it in items:
        groups[signature(it['answer'])].append(it)
    out = [[] for _ in range(K)]
    rnd = random.Random(SEED)
    for kind in (True, False):   # 정형·비정형 비율을 조각마다 맞춘다
        gs = [g for g in groups.values() if g[0]['template'] == kind]
        rnd.shuffle(gs)
        for i, g in enumerate(gs):
            out[i % K].extend(g)
    return out


def example(text, answer):
    return {'messages': messages(text) + [{'role': 'assistant', 'content': target(answer)}]}


def write_split(d, train, aug):
    """학습 조각에서 묶음 단위 10%를 검증(손실 확인용)으로 떼고, 학습 원본에서 나온 변형만 더한다"""
    d.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(SEED)
    ids = sorted({it['acc_id'] for it in train})
    rnd.shuffle(ids)
    val_ids = set(ids[:max(2, len(ids) // 10)])
    tr = [example(it['text'], it['answer']) for it in train if it['acc_id'] not in val_ids]
    tr += [example(a['text'], a['answer']) for a in aug if a['source'] in {it['acc_id'] for it in train} - val_ids]
    va = [example(it['text'], it['answer']) for it in train if it['acc_id'] in val_ids]
    rnd.shuffle(tr)
    for name, rows in (('train', tr), ('valid', va)):
        with open(d / f'{name}.jsonl', 'w') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
    return len(tr), len(va)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('model', choices=MODELS)
    ap.add_argument('--aug', choices=['opus', 'rule', 'both', 'none'], default='opus')
    ap.add_argument('--folds', default=','.join(map(str, range(K))))
    ap.add_argument('--iters', type=int, default=300)
    a = ap.parse_args()
    tag = f'{a.model}-{a.aug}'
    aug = []
    if a.aug in ('opus', 'both'):
        aug += json.load(open(HERE / 'data' / 'augmented.json'))
    if a.aug in ('rule', 'both'):
        aug += json.load(open(HERE / 'data' / 'rule_augmented.json'))
    fs = folds()
    res_path = HERE / 'out' / f'cv-{tag}.json'
    res = json.load(open(res_path)) if res_path.exists() else {'model': a.model, 'aug': a.aug, 'lora': LORA, 'iters': a.iters, 'folds': {}}
    from mlx_lm import generate, load
    for k in map(int, a.folds.split(',')):
        test = fs[k]
        train = [it for j, f in enumerate(fs) if j != k for it in f]
        d = HERE / 'runs' / tag / f'fold{k}'
        n_tr, n_va = write_split(d / 'data', train, aug)
        cmd = [sys.executable, '-m', 'mlx_lm', 'lora', '--model', MODELS[a.model], '--train', '--data', str(d / 'data'),
               '--adapter-path', str(d / 'adapter'), '--iters', str(a.iters), '--mask-prompt', '--save-every', str(a.iters)]
        for kk, v in LORA.items():
            cmd += [f'--{kk}', str(v)]
        t = time.time()
        with open(d / 'train.log', 'w') as lf:
            rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT).returncode
        train_sec = time.time() - t
        logtext = (d / 'train.log').read_text()
        if rc:
            print(logtext[-2000:])
            raise SystemExit(f'조각 {k} 학습 실패')
        model, tok = load(MODELS[a.model], adapter_path=str(d / 'adapter'))
        rows, sec = [], []
        for it in test:
            prompt = tok.apply_chat_template(messages(it['text']), add_generation_prompt=True, tokenize=False)
            t = time.time()
            out = generate(model, tok, prompt=prompt, max_tokens=400, verbose=False)
            sec.append(time.time() - t)
            pred = parse(out)
            rows.append({'acc_id': it['acc_id'], 'text': it['text'], 'answer': it['answer'], 'template': it['template'], 'raw': out,
                         'pred': pred, 'pred_fixed': postprocess_dicts(pred, it['text']) if pred is not None else None})
        val_lines = [ln for ln in logtext.splitlines() if 'Val loss' in ln]
        res['folds'][str(k)] = {'train_n': n_tr, 'valid_n': n_va, 'train_sec': round(train_sec), 'infer_sec': round(sum(sec) / len(sec), 2),
                                'val_loss': val_lines, 'rows': rows}
        json.dump(res, open(res_path, 'w'), ensure_ascii=False, indent=1)
        print(f'조각 {k}: 학습 {n_tr}건 {train_sec / 60:.1f}분 | 시험 {len(test)}건 {score(rows)}', flush=True)
    allrows = [r for f in res['folds'].values() for r in f['rows']]
    res['summary'] = {'그대로': score(allrows), '코드 보정 후': score([{**r, 'pred': r['pred_fixed']} for r in allrows]),
                      '시험 건수': len(allrows)}
    json.dump(res, open(res_path, 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(res['summary'], ensure_ascii=False))


if __name__ == '__main__':
    main()
