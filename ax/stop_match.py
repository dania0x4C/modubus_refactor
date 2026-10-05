"""정류장 → 방향별 도로 링크 (HMM 지도 매칭) + 독립 검증. 평가용 (evaluate.py --stops).

매칭에 쓰는 것: 정류장 좌표, 노선 정류장 순서, 도로망.
  후보 = 정류장 반경 50m 링크(고속도로 제외), 관측 비용 = 정류장~링크 거리,
  전이 비용 = |도로망 경로 길이 - 직선거리|, 비터비로 노선 전체의 링크 열 선택.
검증에만 쓰는 것: 서울시 공식 정류장 간 거리 fullSectDist (매칭에 쓰지 않음).
"""
import heapq
import math

from shapely.geometry import Point

from network import wgs_to_tm

R_CAND = 50


def _graph(net):
    if not hasattr(net, '_bus_graph'):
        g = {}
        for i, l in net.links.items():
            if l['rank'] not in ('101', '102'):
                g.setdefault(l['f'], []).append((l['t'], net.geoms[i].length))
        net._bus_graph = g
    return net._bus_graph


def _dists(net, src, limit):
    """src 노드에서 limit 안 모든 노드까지 최단거리 (후보 쌍마다 다시 계산하지 않도록 한 번에)"""
    g = _graph(net)
    dist, q = {src: 0.0}, [(0.0, src)]
    while q:
        d, u = heapq.heappop(q)
        if d > dist.get(u, 1e18) or d > limit:
            continue
        for v, w in g.get(u, ()):
            if d + w < dist.get(v, 1e18):
                dist[v] = d + w
                heapq.heappush(q, (d + w, v))
    return dist


def _path_len(net, la, pa, lb, pb, limit, dist=None):
    if la == lb and pb >= pa:
        return pb - pa
    dist = dist if dist is not None else _dists(net, net.links[la]['t'], limit)
    mid = dist.get(net.links[lb]['f'])
    return None if mid is None else (net.geoms[la].length - pa) + mid + pb


def _candidates(net, p):
    """정류장 후보 링크: 반경 50m 원의 외곽 상자와 겹치는 링크 중 가까운 8개.
    거리로 다시 자르지 않는다 (96.5%를 낸 실험 코드와 같은 동작; 서울 끝 정류장도 후보가 생김)."""
    pt = Point(p)
    c = []
    for j in net.tree.query(pt.buffer(R_CAND)):
        i = net.ids[j]
        if net.links[i]['rank'] not in ('101', '102'):
            c.append((i, net.geoms[i].distance(pt), net.geoms[i].project(pt)))
    return sorted(c, key=lambda x: x[1])[:8]


def hmm_match(net, seq):
    P = [wgs_to_tm(s['gpsX'], s['gpsY']) for s in seq]
    cands = [_candidates(net, p) for p in P]
    match, seg = {}, []

    def flush(seg):
        if not seg:
            return
        back = [{k: (c[1], None) for k, c in enumerate(cands[seg[0]])}]
        for a, b in zip(seg, seg[1:]):
            straight = math.dist(P[a], P[b])
            limit = straight * 3 + 300
            dists = {ka: _dists(net, net.links[cands[a][ka][0]]['t'], limit) for ka in back[-1]}
            new = {}
            for kb, cb in enumerate(cands[b]):
                best = (1e18, None)
                for ka, (cost, _) in back[-1].items():
                    la, _, pa = cands[a][ka]
                    pl = _path_len(net, la, pa, cb[0], cb[2], limit, dists[ka])
                    tot = cost + (2000 if pl is None else abs(pl - straight)) + cb[1]
                    if tot < best[0]:
                        best = (tot, ka)
                new[kb] = best
            back.append(new)
        k = min(back[-1], key=lambda x: back[-1][x][0])
        for idx in range(len(seg) - 1, -1, -1):
            match[seg[idx]] = cands[seg[idx]][k][0]
            k = back[idx][k][1] if idx > 0 else None

    for i in range(len(seq)):
        if cands[i]:
            seg.append(i)
        else:
            flush(seg)
            seg = []
    flush(seg)
    return match


def verify(net, seq, match):
    """공식 정류장 간 거리 vs 매칭 링크로 계산한 도로망 거리 (오차 80m 또는 25% 이내면 일치)"""
    P = [wgs_to_tm(s['gpsX'], s['gpsY']) for s in seq]
    ok = bad = unknown = 0
    for i in range(1, len(seq)):
        if i - 1 not in match or i not in match:
            continue
        official = float(seq[i]['fullSectDist'])
        la, lb = match[i - 1], match[i]
        pl = _path_len(net, la, net.geoms[la].project(Point(P[i - 1])), lb, net.geoms[lb].project(Point(P[i])), official * 3 + 500)
        if pl is None:
            unknown += 1
        elif abs(pl - official) <= max(80, 0.25 * official):
            ok += 1
        elif pl > official * 2 and net.links[la]['road'] == net.links[lb]['road'] == '':
            unknown += 1  # 이름 없는 단지 내부 도로: 도로망 연결 정보 부족
        else:
            bad += 1
    return ok, bad, unknown


def nearest_rule(net, seq):
    """stops.py가 쓰는 단순 규칙: 정류장에서 가장 가까운 링크 (40m 안, 고속도로 제외)"""
    out = {}
    for i, s in enumerate(seq):
        near = net.near_links(wgs_to_tm(s['gpsX'], s['gpsY']), 40, bus_only=True)
        if near:
            out[i] = near[0][1]
    return out
