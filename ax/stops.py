"""통제 링크 → 영향 정류장·노선.
정류장이 붙은 링크(어느 도로의 어느 방향 차선인가)를 정하는 방법 두 가지:
  rule: 정류장에서 가장 가까운 (고속도로 제외) 링크. 정류장 하나만 본다.
  hmm : 그 정류장을 지나는 노선 전체를 HMM 지도 매칭해서 나온 링크 (노선이 여럿이면 다수결). 기본값.
        구역 노선 172개에서 두 방법이 반대 차선·다른 도로로 갈린 421곳을 공식 거리로 판정:
        HMM만 맞음 257, 규칙만 맞음 37, 둘 다 맞음 67, 둘 다 틀림 60 (region_method_check.py)
        HMM 결과가 없을 때만 rule로 대신한다.
판정: 통제 링크에서 25m 안이고, 붙은 링크가 통제 링크일 것
  → 교차로에서 만나는 다른 도로의 정류장, 한방향 통제일 때 길 건너편 정류장을 걸러낸다.
"""
import math

from shapely.geometry import Point

import apis
from config import STOP_ON_SEGMENT

BOUNDARY = 100
from network import tm_to_wgs, wgs_to_tm


def _sample_points(geom, step=700):
    """구간을 따라 700m마다 조회 지점 (반경 450m 조회로 구간 전체를 덮음)"""
    lines = list(getattr(geom, 'geoms', [geom]))
    pts = []
    for ln in lines:
        n = max(1, math.ceil(ln.length / step))
        pts += [ln.interpolate(ln.length * (k + 0.5) / n) for k in range(n)]
    out = []
    for p in pts:
        if all(p.distance(q) > step / 2 for q in out):
            out.append(p)
    return out


_route_match = {}


def hmm_stop_link(net, ars):
    """정류장 번호 → (HMM 링크, 근거 노선 수). 노선마다 HMM 결과가 다르면 다수결."""
    from collections import Counter
    from stop_match import hmm_match
    votes = Counter()
    for r in apis.routes_by_station(ars):
        rid = r['busRouteId']
        if rid not in _route_match:
            seq = apis.route_stations(rid)
            _route_match[rid] = (seq, hmm_match(net, seq) if len(seq) > 1 else {})
        seq, m = _route_match[rid]
        for i, st in enumerate(seq):
            if st['arsId'] == ars and i in m:
                votes[m[i]] += 1
    if not votes:
        return None, 0
    link, n = votes.most_common(1)[0]
    return link, sum(votes.values())


def affected_stops(net, link_ids, loose_points=(), method='hmm'):
    """loose_points: 위치가 덜 정확한 끝점(카카오로 찾은 넓은 장소) 좌표. 경계 정류장은 이 근처에서만 잡는다."""
    closed = set(link_ids)
    geom = net.geometry(link_ids)
    seen = {}
    for p in _sample_points(geom):
        lon, lat = tm_to_wgs(p.x, p.y)
        for s in apis.stations_by_pos(lon, lat, 450):
            if s['arsId'] and s['arsId'] != '0':  # '0' = 미정차 지점
                seen[s['arsId']] = s
    roads = {net.links[i]['road'] for i in closed}
    stops = []
    for ars, s in seen.items():
        pt = wgs_to_tm(s['gpsX'], s['gpsY'])
        d = geom.distance(Point(pt))
        nearest = net.near_links(pt, 40, bus_only=True)
        if not nearest or d > BOUNDARY:
            continue
        link, how = nearest[0][1], '가장 가까운 링크'
        if method == 'hmm':
            hl, n = hmm_stop_link(net, ars)
            if hl:
                link, how = hl, f'HMM(노선 {n}개)'
        if d <= STOP_ON_SEGMENT and link in closed:
            kind = '구간 위'
        elif (d > STOP_ON_SEGMENT and net.links[link]['road'] in roads and link not in closed
              and any(math.dist(pt, lp) <= BOUNDARY + 50 for lp in loose_points)):
            # 구간 끝 밖 100m 안, 같은 도로, 카카오로 찾은 끝점 근처: 넓은 장소(광장·학교)는 경계가 애매하다 → 추정
            # 교차로 이름으로 찾은 끝점은 정확하므로 경계를 넓히지 않는다 (전체 비교: 정확한 끝점 근처에서는 틀린 경고만 늘었음)
            # (실험: '서울광장' 끝점이 80m 안쪽에 잡혀 시청역더플라자호텔 정류장을 놓침)
            kind = '경계'
        else:
            continue
        stops.append({'arsId': ars, 'stationId': s['stationId'], 'name': s['stationNm'], 'pt': pt,
                      'dist_m': round(d, 1), 'kind': kind, 'link': link, 'link_by': how})
    for st in stops:
        st['routes'] = [{'no': r['busRouteNm'], 'id': r['busRouteId']} for r in apis.routes_by_station(st['arsId'])]
    return stops
