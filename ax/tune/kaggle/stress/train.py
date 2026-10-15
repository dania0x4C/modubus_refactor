"""어려운 문제 전용 시험지(42문제, 학습에 쓰지 않음) 풀기.
- 튜닝 후: 본 실행(modubus-tuning)이 전체 데이터로 학습해 저장한 가중치 + 원문만 입력
- 튜닝 전: 같은 모델 + 짧은 지시문 (튜닝 효과 비교용)
결과: /kaggle/working/stress_results.json
"""
import glob
import json
import os
import subprocess
import sys
import time

os.environ['CUDA_VISIBLE_DEVICES'] = '0'
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-U', 'transformers>=4.57,<5', 'peft<0.18', 'bitsandbytes', 'accelerate'], check=True)

import torch  # noqa: E402
from peft import PeftModel  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig  # noqa: E402

DS = os.path.dirname(glob.glob('/kaggle/input/**/stress.json', recursive=True)[0])
sys.path.insert(0, DS)
import tunelib  # noqa: E402

MODELS = {'qwen3-4b': 'Qwen/Qwen3-4B-Instruct-2507', 'kanana-2-3b': 'kakaocorp/kanana-2-3b-instruct'}
ADAPTERS = {m: (glob.glob(f'/kaggle/input/**/adapters/{m}', recursive=True) or [None])[0] for m in MODELS}
STRESS = json.load(open(f'{DS}/stress.json'))
INSTRUCTION = """서울시 도로 통제 문장을 구간 목록 JSON으로 정리한다. 형식:
{"segments":[{"road":도로 이름,"start":시작 지명|null,"end":끝 지명|null,"point":지점 하나일 때 지명|null,"direction":"한방향"|"양방향"|"불명","closure":"전면"|"차로"|"불명"}]}
지명은 원문 그대로 쓴다. 원문에 없는 내용은 null 또는 "불명". 도로 통제가 아니면 segments는 빈 목록. JSON만 출력한다."""
START = time.time()


def log(*a):
    print(f'[{(time.time() - START) / 60:6.1f}분]', *a, flush=True)


def load(name, adapter):
    tok = AutoTokenizer.from_pretrained(MODELS[name])
    tok.pad_token = tok.pad_token or tok.eos_token
    tok.padding_side = 'left'
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16)
    model = AutoModelForCausalLM.from_pretrained(MODELS[name], quantization_config=bnb, device_map={'': 0}, dtype=torch.float16)
    if adapter:
        model = PeftModel.from_pretrained(model, adapter)
    return tok, model.eval()


@torch.no_grad()
def solve(tok, model, with_instruction):
    ends = sorted({tok.eos_token_id, tok.convert_tokens_to_ids('<|im_end|>')} - {None, tok.unk_token_id})
    rows = []
    for i in range(0, len(STRESS), 8):
        chunk = STRESS[i:i + 8]
        prompts = [tok.apply_chat_template([{'role': 'user', 'content': (f'{INSTRUCTION}\n\n원문: ' if with_instruction else '') + x['text'].strip()}],
                                           add_generation_prompt=True, tokenize=False) for x in chunk]
        enc = tok(prompts, return_tensors='pt', padding=True, add_special_tokens=False).to(0)
        out = model.generate(**enc, max_new_tokens=300, do_sample=False, eos_token_id=ends, pad_token_id=tok.pad_token_id)
        for x, o in zip(chunk, out):
            raw = tok.decode(o[enc['input_ids'].shape[1]:], skip_special_tokens=True)
            pred = tunelib.parse(raw)
            rows.append({'id': x['id'], 'category': x['category'], 'answer': x['answer'], 'template': False, 'raw': raw, 'pred': pred,
                         'pred_fixed': tunelib.postprocess(pred, x['text']) if pred is not None else None})
    return rows


res = {}
for name in MODELS:
    for tuned in (True, False):
        if tuned and not ADAPTERS[name]:
            log('가중치 없음, 건너뜀', name)
            continue
        tok, model = load(name, ADAPTERS[name] if tuned else None)
        key = f"{name}-{'튜닝 후' if tuned else '튜닝 전'}"
        rows = solve(tok, model, with_instruction=not tuned)
        res[key] = {'score_fixed': tunelib.score(rows, 'pred_fixed'), 'rows': rows}
        log(key, res[key]['score_fixed'])
        del model
        torch.cuda.empty_cache()
json.dump(res, open('/kaggle/working/stress_results.json', 'w'), ensure_ascii=False, indent=1)
log('완료')
