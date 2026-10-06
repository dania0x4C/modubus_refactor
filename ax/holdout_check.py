"""처음 보는 통제(평가 데이터에 없는 것)에서 원문 해석 일치율: 서비스 모델(Haiku) vs 다른 채점자(Opus)가 따로 정리한 결과.
정답이 없으므로 '정확도'가 아니라 '두 모델의 일치율'이다. 다른 필드만 출력해 사람이 볼 대상을 좁힌다.

  python holdout_check.py out/report-....json
"""
import json
import sys
from collections import Counter

import anthropic

from config import ROOT, env
from evaluate import FIELDS, NAMES, same
from extract import Extraction, ai_extract
from label_check import GUIDE, MODEL


def main(report_path):
    rep = json.load(open(report_path))
    known = {i['incident']['acc_id'] for i in json.load(open(ROOT / 'eval' / 'incidents.json'))['items']}
    new = [i for i in rep['incidents'] if i['acc_id'] not in known]
    client = anthropic.Anthropic(api_key=env('ANTHROPIC_API_KEY'))
    agree, total, diffs, count_ok = Counter(), 0, [], 0
    out = []
    for it in new:
        text = it['incident']['acc_info']
        ref = [s.model_dump() for s in client.messages.parse(model=MODEL, max_tokens=8000, system=GUIDE,
               messages=[{'role': 'user', 'content': text}], output_format=Extraction).parsed_output.segments]
        got = [s.model_dump() for s in ai_extract(text, raw=True)[0]]
        out.append({'acc_id': it['acc_id'], 'text': text, 'opus': ref, 'haiku': got})
        count_ok += len(ref) == len(got)
        for a in ref:
            g = max(got, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
            total += 1
            for f in FIELDS:
                ok = g is not None and ((g[f] == a[f]) if f in ('direction', 'closure') else ((not g[f]) if not a[f] else same(g[f], a[f])))
                agree[f] += ok
                if not ok:
                    diffs.append(f"[{it['acc_id']}] {NAMES[f]}: Opus {a[f]!r} / Haiku {g[f] if g else None!r} | {text[:60]!r}")
    R = {'통제': len(new), '구간(Opus 기준)': total, '구간 개수 일치(건)': f'{count_ok}/{len(new)}',
         '필드 일치': {NAMES[f]: f'{agree[f]}/{total}' for f in FIELDS}, '다른 필드': diffs}
    print(json.dumps(R, ensure_ascii=False, indent=1))
    (ROOT / 'eval' / 'holdout_check.json').write_text(json.dumps({'summary': R, 'items': out}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main(sys.argv[1])
