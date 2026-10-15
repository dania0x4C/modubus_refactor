"""튜닝 실험 공통: 후보 모델, 입력 형식(짧은 지시문 + 원문), 출력 파싱, 채점."""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from scoring import FIELDS, diff  # noqa: E402

MODELS = {
    'kanana-2-3b': 'mlx-community/kanana-2-3b-instruct-4bit',
    'qwen3-4b': 'mlx-community/Qwen3-4B-Instruct-2507-4bit',
}

# 지금 서비스(Haiku) 지시문보다 훨씬 짧게: 튜닝 후에는 형식을 모델이 배우므로 길게 설명하지 않는다
INSTRUCTION = """서울시 도로 통제 문장을 구간 목록 JSON으로 정리한다. 형식:
{"segments":[{"road":도로 이름,"start":시작 지명|null,"end":끝 지명|null,"point":지점 하나일 때 지명|null,"direction":"한방향"|"양방향"|"불명","closure":"전면"|"차로"|"불명"}]}
지명은 원문 그대로 쓴다. 원문에 없는 내용은 null 또는 "불명". 도로 통제가 아니면 segments는 빈 목록. JSON만 출력한다."""


def messages(text, with_instruction=True):
    user = f'{INSTRUCTION}\n\n원문: {text.strip()}' if with_instruction else text.strip()
    return [{'role': 'user', 'content': user}]


def target(answer):
    return json.dumps({'segments': [{f: s[f] for f in FIELDS} for s in answer]}, ensure_ascii=False)


def parse(out):
    """모델 출력 → 구간 목록. 형식이 깨지면 None"""
    m = re.search(r'\{.*\}', out, re.S)
    if not m:
        return None
    try:
        segs = json.loads(m.group(0)).get('segments')
    except (json.JSONDecodeError, AttributeError):
        return None
    if not isinstance(segs, list):
        return None
    out = []
    for s in segs:
        if not isinstance(s, dict):
            return None
        out.append({f: (s.get(f) if s.get(f) not in ('', 'null') else None) for f in FIELDS})
        for f, allowed in (('direction', ('한방향', '양방향', '불명')), ('closure', ('전면', '차로', '불명'))):
            if out[-1][f] not in allowed:
                out[-1][f] = '불명'
        out[-1]['road'] = out[-1]['road'] or ''
    return out


def score(rows):
    """rows: [{'answer', 'pred'(None=형식 깨짐), 'template'}] → 요약"""
    n = len(rows)
    ok = [r for r in rows if r['pred'] is not None and not diff(r['pred'], r['answer'])]
    broken = sum(r['pred'] is None for r in rows)
    field_bad = {'direction': 0, 'closure': 0}
    for r in rows:
        for d in diff(r['pred'] or [], r['answer']):
            for f in field_bad:
                if d[0].endswith('.' + f):
                    field_bad[f] += 1
    nt = [r for r in rows if not r['template']]
    return {'전체': f'{len(ok)}/{n} ({len(ok) * 100 // max(1, n)}%)',
            '비정형': f'{sum(not r["template"] for r in ok)}/{len(nt)} ({sum(not r["template"] for r in ok) * 100 // max(1, len(nt))}%)',
            '형식 깨짐': broken, '방향 오류': field_bad['direction'], '통제 종류 오류': field_bad['closure']}
