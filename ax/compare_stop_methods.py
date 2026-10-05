"""영향 정류장 판정: 단순 규칙(가장 가까운 링크) vs HMM. 통제 평가셋 전체에서 달라지는 정류장을 모두 보여 준다.
달라진 정류장마다 독립 근거: 그 정류장에 붙인 링크로 계산한 앞뒤 정류장 간 거리가 공식 거리와 맞는지(노선별).
"""
import json
import math

from shapely.geometry import Point

import apis
from config import ROOT
from extract import ai_extract
from locate import locate_incident
from network import Network, wgs_to_tm
from stop_match import _path_len
from stops import _route_match, affected_stops, hmm_stop_link


def bearing_name(net, lid, pt):
    g = net.geoms[lid]
    d = g.project(Point(pt))
    a, b = g.interpolate(max(0, d - 10)), g.interpolate(min(g.length, d + 10))
    deg = math.degrees(math.atan2(b.x - a.x, b.y - a.y)) % 360
    return f"{net.links[lid]['road'] or '(이름 없음)'} {['북', '북동', '동', '남동', '남', '남서', '서', '북서'][int((deg + 22.5) // 45) % 8]}쪽 방향"


def distance_check(net, ars, link):
    """이 정류장을 link에 붙였을 때, 노선별 앞뒤 구간이 공식 거리와 맞는 수 / 전체 (다른 정류장은 HMM 결과 사용)"""
    ok = n = 0
    for rid, (seq, m) in _route_match.items():
        for i, st in enumerate(seq):
            if st['arsId'] != ars:
                continue
            P = [wgs_to_tm(s['gpsX'], s['gpsY']) for s in seq]
            for a, b in ((i - 1, i), (i, i + 1)):
                if a < 0 or b >= len(seq) or a not in m or b not in m:
                    continue
                la = link if a == i else m[a]
                lb = link if b == i else m[b]
                official = float(seq[b]['fullSectDist'])
                pl = _path_len(net, la, net.geoms[la].project(Point(P[a])), lb, net.geoms[lb].project(Point(P[b])), official * 3 + 500)
                n += 1
                ok += pl is not None and abs(pl - official) <= max(80, 0.25 * official)
    return ok, n


def main():
    net = Network()
    data = json.load(open(ROOT / 'eval' / 'incidents.json'))['items']
    rows, same = [], 0
    for it in data:
        inc = it['incident']
        segs, _ = ai_extract(inc['acc_info'])
        for s in locate_incident(net, inc, segs)['segments']:
            if s['grade'] == '미특정':
                continue
            a = {st['arsId']: st for st in affected_stops(net, s['links'], s.get('loose_points', ()), 'rule')}
            b = {st['arsId']: st for st in affected_stops(net, s['links'], s.get('loose_points', ()), 'hmm')}
            same += len(set(a) & set(b))
            for ars in sorted(set(a) ^ set(b)):
                st = a.get(ars) or b[ars]
                pt = st['pt']
                rule_link = net.near_links(pt, 40, bus_only=True)[0][1]
                hmm_link, nroutes = hmm_stop_link(net, ars)
                rows.append({
                    'segment': f"{s['segment']['road']} ({s['segment']['direction']} {s['segment']['closure']})",
                    'stop': f"{st['name']} ({ars})",
                    'result': '규칙만 영향 정류장' if ars in a else 'HMM만 영향 정류장',
                    'rule_link': bearing_name(net, rule_link, pt), 'hmm_link': bearing_name(net, hmm_link, pt) if hmm_link else None,
                    'rule_distance_ok': '%d/%d' % distance_check(net, ars, rule_link),
                    'hmm_distance_ok': '%d/%d' % distance_check(net, ars, hmm_link) if hmm_link else None,
                })
    print(f'두 방법 모두 영향 정류장: {same}곳, 한쪽만: {len(rows)}곳')
    for r in rows:
        print(f"- [{r['segment']}] {r['stop']}: {r['result']}\n    규칙: {r['rule_link']} (공식 거리 일치 {r['rule_distance_ok']})"
              f"\n    HMM : {r['hmm_link']} (공식 거리 일치 {r['hmm_distance_ok']})")
    print('외부 호출', dict(apis.calls))
    (ROOT / 'eval' / 'stop_method_compare.json').write_text(json.dumps({'same': same, 'diff': rows}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
