"""실제 데이터 위치 검증: 돌발정보 공식 도로 링크(link_id 앞 8자리 = 서울시 표준 링크)가 찾은 통제 구간 안에 방향까지 맞게 들어 있는가.
사람 정답 없이 공식 데이터로 위치를 확인한다. 대상: 보관된 원문 전체(archive.py) + 평가셋. DB·외부 호출 없음(캐시 사용).

  python official_check.py               # 요약과 불일치 목록
  python official_check.py out.json      # 통제별 결과를 파일로 (규칙 변경 전후 비교용)

한계: 공식 링크는 통제 구간 전체가 아니라 대표 한 칸이다. 위치가 맞는지는 확인되지만 범위(시작~끝)까지는 아니다.
"""
import json
import sys

from archive import load
from config import ROOT
import os

from extract import ai_cached, ai_extract, extract
from locate import locate_incident, official_links
from network import Network

FIELDS = ('acc_type', 'grs80tm_x', 'grs80tm_y', 'link_id')


def incidents():
    items = {}
    for f in ('incidents.json', 'holdout_incidents.json', 'fresh_incidents.json'):
        p = ROOT / 'eval' / f
        if p.exists():
            for i in json.load(open(p))['items']:
                items[i['incident']['acc_id']] = i['incident']
    for k, e in load().items():
        if k not in items or not items[k].get('link_id'):
            items[k] = {'acc_id': k, 'acc_info': e['versions'][-1]['text'], **{x: e.get(x) for x in FIELDS}}
    return items


def main(out_path=None):
    net = Network()
    out = {}
    mode = os.environ.get('EXTRACT', 'rule')   # rule: 규칙 우선(서비스와 같음) / ai: AI 먼저(예전 방식, 비교용)
    for k, inc in incidents().items():
        if os.environ.get('CACHED_ONLY') and not ai_cached(inc['acc_info']):
            continue   # AI 해석 캐시가 없는 원문은 건너뜀 (API를 부르지 않고 전후 비교할 때)
        segs = ai_extract(inc['acc_info'])[0] if mode == 'ai' else extract(inc['acc_info'])[0]
        loc = locate_incident(net, inc, segs)
        off = set(official_links(net, inc))
        segs_out = [{'road': s['segment']['road'], 'start': s['segment']['start'], 'end': s['segment']['end'],
                     'grade': '버스 무관' if s.get('bus_free') else s['grade'], 'kind': s.get('kind'), 'official_added': bool(s.get('official_added')),
                     'ends': [e and e['name'] for e in s.get('endpoints') or []], 'links': sorted(s['links'])} for s in loc['segments']]
        out[k] = {'official': bool(off), 'hit': None if not off else any(off & set(s['links']) for s in loc['segments'] if s['links']),
                  'bus': any(s['grade'] != '버스 무관' for s in segs_out), 'segments': segs_out}
    if out_path:
        json.dump(out, open(out_path, 'w'), ensure_ascii=False, indent=1)
    # 공식 링크를 범위에 더했거나 공식 링크로 대신한 통제는 일치가 당연하므로 정확도 계산에서 뺀다
    by_official = {k for k, v in out.items() if any(s['official_added'] or s['kind'] == '공식 링크' for s in v['segments'])}
    ok = [k for k, v in out.items() if v['official'] and v['bus'] and any(s['links'] for s in v['segments']) and k not in by_official]
    hit = sum(out[k]['hit'] for k in ok)
    print(f'통제 {len(out)} | 공식 링크로 확인 가능(버스 도로, 위치 찾음) {len(ok)} | 일치 {hit} ({hit * 100 / max(1, len(ok)):.0f}%)'
          f' | 공식 링크를 써서 위치를 잡은 통제 {len(by_official)}건은 제외')
    for k in ok:
        if not out[k]['hit']:
            print('  불일치', k, [(s['road'], s['start'], s['end'], s['ends'], s['grade'], s['kind']) for s in out[k]['segments']])
    return out


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
