"""모두버스 통제 문장 해석 모델 QLoRA 실험 (캐글 GPU T4).
MODE='smoke': 돌아가는지 확인 (모델 하나, 한 조각, 짧은 학습, 시험 8건)
MODE='check': 효과 확인 (Qwen 첫 조각만 끝까지 학습하고 그 조각 전체 시험)
MODE='full' : 교차 검증(변형 조건 비교) + 형식 빼고 시험 + 전체 데이터 학습 가중치 저장
결과: /kaggle/working/results/*.json, /kaggle/working/adapters/<모델>/ (full)
"""
MODE = 'full'

import glob
import json
import os

WORKER = os.environ.get('WORKER')   # None이면 지휘 프로세스, '0'/'1'이면 GPU 한 장씩 맡은 작업 프로세스
if WORKER is not None:
    os.environ['CUDA_VISIBLE_DEVICES'] = WORKER   # 캐글 T4 x2: 작업 프로세스마다 한 장만 보게 해 자동 병렬(DataParallel) 충돌을 막는다
import random
import subprocess
import sys
import time

if WORKER is None:
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-U', 'transformers>=4.57,<5', 'peft<0.18', 'bitsandbytes', 'accelerate'], check=True)

import torch  # noqa: E402
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training  # noqa: E402
from transformers import (AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, Trainer,  # noqa: E402
                          TrainingArguments)

DS = os.path.dirname(glob.glob('/kaggle/input/**/items.json', recursive=True)[0])
sys.path.insert(0, DS)
import tunelib  # noqa: E402

MODELS = {'qwen3-4b': 'Qwen/Qwen3-4B-Instruct-2507', 'kanana-2-3b': 'kakaocorp/kanana-2-3b-instruct'}
OUT = '/kaggle/working/results'
os.makedirs(OUT, exist_ok=True)
START, BUDGET = time.time(), 10 * 3600     # 캐글 GPU 세션 12시간 중 10시간까지만 새 실험 시작
EPOCHS, LR, MICRO, ACCUM, MAXLEN, RANK = 1, 2e-4, 4, 2, 512, 16   # 확인 실행에서 손실이 20단계 만에 0.001대로 떨어져 1바퀴로 충분
SEED = 0

data = json.load(open(f'{DS}/items.json'))
ITEMS, HOLDOUT = data['items'], data['holdout']
AUG = {'opus': json.load(open(f'{DS}/augmented.json')), 'rule': json.load(open(f'{DS}/rule_augmented.json'))}
AUG['both'], AUG['none'] = AUG['opus'] + AUG['rule'], []
FRESH = json.load(open(f'{DS}/fresh.json')) if os.path.exists(f'{DS}/fresh.json') else []   # 정답 세트 이후 새로 받은 실제 통제 (정답 없음)
_tok = {}


def log(*a):
    print(f'[{(time.time() - START) / 60:6.1f}분]', *a, flush=True)


def tokenizer(name):
    if name not in _tok:
        t = AutoTokenizer.from_pretrained(MODELS[name])
        t.pad_token = t.pad_token or t.eos_token
        _tok[name] = t
    return _tok[name]


def end_ids(tok):
    ids = {tok.eos_token_id}
    im_end = tok.convert_tokens_to_ids('<|im_end|>')
    if isinstance(im_end, int) and im_end != tok.unk_token_id:
        ids.add(im_end)
    return sorted(i for i in ids if i is not None)


def prompt_text(tok, text):
    # 튜닝 모델은 지시문 없이 원문만 받는다 (형식은 학습으로 익힘, 입력이 짧아 학습·추론이 빠름)
    return tok.apply_chat_template([{'role': 'user', 'content': text.strip()}], add_generation_prompt=True, tokenize=False)


def encode(tok, text, answer):
    p = tok(prompt_text(tok, text), add_special_tokens=False)['input_ids']
    a = tok(tunelib.target(answer), add_special_tokens=False)['input_ids'] + [end_ids(tok)[-1]]
    ids = (p + a)[:MAXLEN]
    return {'input_ids': ids, 'labels': ([-100] * len(p) + a)[:MAXLEN]}   # 질문 부분은 손실에서 제외


def collate(batch, pad):
    n = max(len(b['input_ids']) for b in batch)
    return {'input_ids': torch.tensor([b['input_ids'] + [pad] * (n - len(b['input_ids'])) for b in batch]),
            'labels': torch.tensor([b['labels'] + [-100] * (n - len(b['labels'])) for b in batch]),
            'attention_mask': torch.tensor([[1] * len(b['input_ids']) + [0] * (n - len(b['input_ids'])) for b in batch])}


def base_model(name):
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.float16)   # T4는 bfloat16 미지원
    return AutoModelForCausalLM.from_pretrained(MODELS[name], quantization_config=bnb, device_map={'': 0}, dtype=torch.float16)


def train(name, examples, max_steps=-1):
    tok = tokenizer(name)
    model = prepare_model_for_kbit_training(base_model(name), use_gradient_checkpointing=True)
    model = get_peft_model(model, LoraConfig(r=RANK, lora_alpha=RANK * 2, lora_dropout=0.05, task_type='CAUSAL_LM',
                                             target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj']))
    ds = [encode(tok, t, a) for t, a in examples]
    args = TrainingArguments(output_dir='/tmp/run', per_device_train_batch_size=MICRO, gradient_accumulation_steps=ACCUM,
                             num_train_epochs=EPOCHS, max_steps=max_steps, learning_rate=LR, lr_scheduler_type='cosine',
                             warmup_steps=5, fp16=True, logging_steps=20, save_strategy='no', report_to='none',
                             optim='paged_adamw_8bit', remove_unused_columns=False, seed=SEED, gradient_checkpointing=True)
    t = time.time()
    tr = Trainer(model=model, args=args, train_dataset=ds, data_collator=lambda b: collate(b, tok.pad_token_id))
    tr.train()
    losses = [round(h['loss'], 4) for h in tr.state.log_history if 'loss' in h]
    return model, {'train_sec': round(time.time() - t), 'n_train': len(ds), 'loss': losses}


@torch.no_grad()
def evaluate(name, model, items, bs=8):
    tok = tokenizer(name)
    tok.padding_side = 'left'
    model.eval()
    rows, t = [], time.time()
    for i in range(0, len(items), bs):
        chunk = items[i:i + bs]
        enc = tok([prompt_text(tok, it['text']) for it in chunk], return_tensors='pt', padding=True, add_special_tokens=False).to(0)
        out = model.generate(**enc, max_new_tokens=256, do_sample=False, eos_token_id=end_ids(tok), pad_token_id=tok.pad_token_id)
        for it, o in zip(chunk, out):
            raw = tok.decode(o[enc['input_ids'].shape[1]:], skip_special_tokens=True)
            pred = tunelib.parse(raw)
            rows.append({'acc_id': it['acc_id'], 'answer': it['answer'], 'template': it['template'], 'format': it['format'],
                         'raw': raw, 'pred': pred, 'pred_fixed': tunelib.postprocess(pred, it['text']) if pred is not None else None})
    tok.padding_side = 'right'
    return rows, round((time.time() - t) / max(1, len(items)), 2)


def seg_key(s):
    f = lambda v: ''.join((v or '').split())
    return (f(s['road']), f(s['start']), f(s['end']), f(s['point']))


def examples_for(train_items, aug, test_items=()):
    """학습 예시. 시험 문장의 구간(도로·시작·끝·지점)이 들어간 학습 문장은 실제·변형 모두 뺀다.
    - 규칙 변형 S1은 다른 정답의 구간을 끼워 넣으므로, 이 검사 없이는 시험 답이 학습에 샌다 (첫 확인에서 28건 중 9건)
    - 같은 구간의 공사가 날짜·차로만 바꿔 다시 공지된 실제 문장도 뺀다 (엄격한 평가)"""
    banned = {seg_key(s) for it in test_items for s in it['answer']}
    train_items = [it for it in train_items if not banned & {seg_key(s) for s in it['answer']}]
    ids = {it['acc_id'] for it in train_items}
    ex = [(it['text'], it['answer']) for it in train_items]
    ex += [(a['text'], a['answer']) for a in AUG[aug]
           if a['source'] in ids and not banned & {seg_key(s) for s in a['answer']}]
    random.Random(SEED).shuffle(ex)
    return ex


def run(exp, name, train_items, test_items, aug, max_steps=-1, save_adapter=None):
    path = f'{OUT}/{exp}.json'
    if os.path.exists(path):
        return
    if time.time() - START > BUDGET:
        log('시간 한도로 건너뜀', exp)
        return
    log('시작', exp, f'학습 원문 {len(train_items)}건, 시험 {len(test_items)}건')
    model, info = train(name, examples_for(train_items, aug, test_items), max_steps)
    rows, sec = evaluate(name, model, test_items) if test_items else ([], None)
    fresh = evaluate(name, model, FRESH)[0] if save_adapter and FRESH else []   # 전체 학습 모델로 새 문장 예측
    if save_adapter:
        model.save_pretrained(save_adapter)
        tokenizer(name).save_pretrained(save_adapter)
    res = {'exp': exp, 'model': name, 'aug': aug, **info, 'infer_sec': sec, 'rows': rows, 'fresh': fresh,
           'score': tunelib.score(rows) if rows else None, 'score_fixed': tunelib.score(rows, 'pred_fixed') if rows else None}
    json.dump(res, open(path, 'w'), ensure_ascii=False, indent=1)
    log('끝', exp, f"학습 {info['train_sec'] / 60:.1f}분", res['score_fixed'])
    del model
    torch.cuda.empty_cache()


def cv(name, aug, folds=range(5)):
    for k in folds:
        run(f'cv-{name}-{aug}-f{k}', name, [it for it in ITEMS if it['fold'] != k], [it for it in ITEMS if it['fold'] == k], aug)


def holdout(name, aug):
    for g, fmts in HOLDOUT.items():
        run(f'ho-{name}-{aug}-{g}', name, [it for it in ITEMS if it['format'] not in fmts], [it for it in ITEMS if it['format'] in fmts], aug)


EXPERIMENTS = []   # (이름, 모델, 학습, 시험, 변형, 가중치 저장 위치) 우선순위 순서


def add_cv(name, aug):
    for k in range(5):
        EXPERIMENTS.append((f'cv-{name}-{aug}-f{k}', name, [it for it in ITEMS if it['fold'] != k], [it for it in ITEMS if it['fold'] == k], aug, None))


def add_holdout(name, aug):
    for g, fmts in HOLDOUT.items():
        EXPERIMENTS.append((f'ho-{name}-{aug}-{g}', name, [it for it in ITEMS if it['format'] not in fmts], [it for it in ITEMS if it['format'] in fmts], aug, None))


if MODE == 'check':
    add_cv('qwen3-4b', 'both')
    EXPERIMENTS[:] = EXPERIMENTS[:1]
elif MODE == 'smoke':
    EXPERIMENTS.append(('smoke', 'qwen3-4b', [it for it in ITEMS if it['fold'] != 0], [it for it in ITEMS if it['fold'] == 0][:8], 'both', None))
else:
    add_cv('qwen3-4b', 'both')
    add_cv('kanana-2-3b', 'both')
    add_holdout('qwen3-4b', 'both')
    add_holdout('kanana-2-3b', 'both')
    for name in MODELS:   # 전체 데이터로 학습한 가중치: 시험지·양자화 비교·실사용
        EXPERIMENTS.append((f'full-{name}-both', name, ITEMS, [], 'both', f'/kaggle/working/adapters/{name}'))
    add_cv('qwen3-4b', 'none')
    add_cv('kanana-2-3b', 'none')
    add_cv('qwen3-4b', 'opus')
    add_cv('qwen3-4b', 'rule')

if WORKER is None:
    log('GPU', torch.cuda.device_count(), '장 | 원문', len(ITEMS), '| 변형', {k: len(v) for k, v in AUG.items()}, '| 실험', len(EXPERIMENTS))
    from huggingface_hub import snapshot_download
    for name in {e[1] for e in EXPERIMENTS}:
        snapshot_download(MODELS[name])   # 두 작업 프로세스가 동시에 내려받지 않게 미리 받아 둔다
    n = min(2, torch.cuda.device_count()) if MODE == 'full' else 1
    procs = [subprocess.Popen([sys.executable, __file__], env={**os.environ, 'WORKER': str(i), 'WORKERS': str(n)}) for i in range(n)]
    codes = [p.wait() for p in procs]
    log('작업 프로세스 종료 코드', codes)
    summary = {}
    for p in sorted(glob.glob(f'{OUT}/*.json')):
        r = json.load(open(p))
        summary[r['exp']] = {k: r[k] for k in ('score', 'score_fixed', 'train_sec', 'infer_sec', 'n_train')}
    json.dump(summary, open('/kaggle/working/summary.json', 'w'), ensure_ascii=False, indent=1)
    log('완료', len(summary), '개 실험')
else:
    w, n = int(WORKER), int(os.environ['WORKERS'])
    for exp, name, tr, te, aug, save in EXPERIMENTS[w::n]:
        run(exp, name, tr, te, aug, save_adapter=save)
