"""평가 정답 검증: 다른 채점자(더 강한 모델)가 기존 정답을 보지 않고 따로 정답을 쓴 뒤, 기존 정답과 다른 항목만 출력.
두 채점자가 같으면 정답을 더 믿을 수 있고, 다르면 그 항목만 원문·외부 자료로 따로 조사한다.
"""
import json

import anthropic

from config import ROOT, env
from evaluate import FIELDS, same
from extract import SYSTEM, Extraction

MODEL = 'claude-opus-5-5'
GUIDE = SYSTEM + """
- 평가용 정답을 만드는 중이다. 애매하면 원문 표현을 가장 문자 그대로 따른다."""


def main():
    client = anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'))
    data = json.load(open(ROOT / 'eval' / 'incidents.json'))['items']
    out, diffs = [], []
    for it in data:
        text = it['incident']['acc_info']
        res = client.messages.parse(model=MODEL, max_tokens=8000, system=GUIDE,
                                    messages=[{'role': 'user', 'content': text}], output_format=Extraction)
        segs = [s.model_dump() for s in res.parsed_output.segments]
        out.append({'acc_id': it['incident']['acc_id'], 'segments': segs})
        for a in it['answer_segments']:
            g = max(segs, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
            for f in FIELDS:
                if g is None:
                    diffs.append((it['incident']['acc_id'], a['road'], f, a[f], '(구간 없음)'))
                    continue
                ok = g[f] == a[f] if f in ('direction', 'closure') else ((not g[f]) if a[f] is None else same(g[f], a[f]))
                if not ok:
                    diffs.append((it['incident']['acc_id'], a['road'], f, a[f], g[f]))
    (ROOT / 'eval' / 'label_check.json').write_text(json.dumps({'model': MODEL, 'labels': out, 'diffs': diffs}, ensure_ascii=False, indent=1))
    n = sum(len(it['answer_segments']) for it in data) * len(FIELDS)
    print(f'필드 {n}개 중 두 채점자가 다른 것 {len(diffs)}개')
    for d in diffs:
        print(f'  [{d[0]} {d[1]}] {d[2]}: 기존 정답 {d[3]!r} / {MODEL} {d[4]!r}')


if __name__ == '__main__':
    main()
