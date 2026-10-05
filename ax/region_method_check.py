"""구역 노선 전체에서 단순 규칙과 HMM이 다른 링크를 고른 정류장만 모아, 어느 쪽이 공식 거리와 맞는지 센다.
(정류장 하나의 링크만 바꾸고 앞뒤 정류장은 HMM 결과 그대로 둔 채 앞뒤 구간 거리를 공식 거리와 비교)
"""
import json
from collections import Counter

from shapely.geometry import Point

import apis
from config import ROOT
from evaluate import _same_dir
from network import Network, wgs_to_tm
from region_eval import CENTER, RADIUS
from stop_match import _path_len, hmm_match, nearest_rule
import math


def pair_ok(net, seq, P, m, i, link):
    ok = n = 0
    for a, b in ((i - 1, i), (i, i + 1)):
        if a < 0 or b >= len(seq) or a not in m or b not in m:
            continue
        la, lb = (link if a == i else m[a]), (link if b == i else m[b])
        official = float(seq[b]['fullSectDist'])
        pl = _path_len(net, la, net.geoms[la].project(Point(P[a])), lb, net.geoms[lb].project(Point(P[b])), official * 3 + 500)
        n += 1
        ok += pl is not None and abs(pl - official) <= max(80, 0.25 * official)
    return ok, n


def main():
    net = Network()
    c = wgs_to_tm(*CENTER)
    stops = [s for s in apis.stations_by_pos(CENTER[0], CENTER[1], RADIUS)
             if s['arsId'] and s['arsId'] != '0' and math.dist(c, wgs_to_tm(s['gpsX'], s['gpsY'])) <= RADIUS]
    routes = {r['busRouteId'] for s in stops for r in apis.routes_by_station(s['arsId'])}
    res, kinds, seen = Counter(), Counter(), set()
    examples = []
    for rid in sorted(routes):
        seq = apis.route_stations(rid)
        if len(seq) < 2:
            continue
        m, near = hmm_match(net, seq), nearest_rule(net, seq)
        P = [wgs_to_tm(s['gpsX'], s['gpsY']) for s in seq]
        for i in m:
            if i not in near or near[i] == m[i]:
                continue
            key = (seq[i]['arsId'], rid)
            if seq[i]['arsId'] in ('', '0') or '미정차' in seq[i]['stationNm'] or key in seen:
                continue
            seen.add(key)
            same_road = net.links[m[i]]['road'] == net.links[near[i]]['road']
            kind = '같은 링크 아님·같은 도로 같은 방향' if same_road and _same_dir(net, m[i], near[i], seq[i]) else (
                '같은 도로 반대 방향' if same_road else '다른 도로')
            kinds[kind] += 1
            if kind.startswith('같은 링크 아님'):
                continue  # 같은 도로·같은 방향의 이웃 링크: 영향 판정에 거의 차이 없음
            h, r = pair_ok(net, seq, P, m, i, m[i]), pair_ok(net, seq, P, m, i, near[i])
            if h[1] == 0:
                continue
            hv, rv = h[0] == h[1], r[0] == r[1]
            verdict = 'HMM만 맞음' if hv and not rv else '규칙만 맞음' if rv and not hv else '둘 다 맞음' if hv else '둘 다 틀림'
            res[verdict] += 1
            if len(examples) < 12 and verdict != '둘 다 맞음':
                examples.append(f"{seq[i]['stationNm']}({seq[i]['arsId']}) [{kind}] HMM={net.links[m[i]]['road']} 규칙={net.links[near[i]]['road']} → {verdict}")
    R = {'두 방법이 다른 링크를 고른 정류장(노선별, 미정차 제외)': sum(kinds.values()), '유형': dict(kinds),
         '영향 판정이 달라질 수 있는 것(반대 방향·다른 도로) 중 공식 거리로 판정': dict(res), '예시': examples,
         '외부 호출': dict(apis.calls)}
    print(json.dumps(R, ensure_ascii=False, indent=1))
    (ROOT / 'eval' / 'region_method_check.json').write_text(json.dumps(R, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
