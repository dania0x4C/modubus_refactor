"""도로망(방향별 링크) 조회. 좌표계는 EPSG:5186(m). 돌발정보 좌표(EPSG:5181)는 북쪽 값 +100,000m."""
import heapq
import math
import pickle
from collections import defaultdict

from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.ops import unary_union
from shapely.strtree import STRtree

from config import DATA

EXPRESSWAY = ('101', '102')  # 고속국도·도시고속도로: 버스 정류장 매칭에서 제외
_to5186 = Transformer.from_crs(4326, 5186, always_xy=True)
_to4326 = Transformer.from_crs(5186, 4326, always_xy=True)


def wgs_to_tm(lon, lat):
    return _to5186.transform(float(lon), float(lat))


def tm_to_wgs(x, y):
    return _to4326.transform(x, y)


def acc_to_tm(x, y):
    """돌발정보 GRS80 TM(EPSG:5181) → EPSG:5186"""
    return float(x), float(y) + 100000


class Network:
    def __init__(self):
        self.links = pickle.load(open(DATA / 'seoul_links.pkl', 'rb'))
        self.nodes = pickle.load(open(DATA / 'seoul_nodes.pkl', 'rb'))
        self.ids = list(self.links)
        self.geoms = {i: LineString(self.links[i]['pts']) for i in self.ids}
        self.tree = STRtree([self.geoms[i] for i in self.ids])
        self.road_links = defaultdict(list)
        for i, l in self.links.items():
            self.road_links[l['road']].append(i)
        self._graphs = {}

    def road_nodes(self, road):
        return {n for i in self.road_links.get(road, ()) for n in (self.links[i]['f'], self.links[i]['t']) if n in self.nodes}

    def near_links(self, pt, r, bus_only=False):
        """(거리, 링크 id) 목록, 가까운 순"""
        p = Point(pt)
        out = []
        for j in self.tree.query(p.buffer(r)):
            i = self.ids[j]
            if bus_only and self.links[i]['rank'] in EXPRESSWAY:
                continue
            d = self.geoms[i].distance(p)
            if d <= r:
                out.append((d, i))
        return sorted(out)

    def cluster(self, road, nid, r):
        """큰 교차로는 노드가 여러 개 → 반경 r 안 같은 도로 노드 묶음"""
        c = self.nodes[nid]['pt']
        return {n for n in self.road_nodes(road) if math.dist(self.nodes[n]['pt'], c) <= r}

    def chain(self, road, starts, ends):
        """같은 도로 링크만 따라 starts → ends 최단 연결. (길이, [링크]) 또는 None"""
        if road not in self._graphs:
            g = defaultdict(list)
            for i in self.road_links.get(road, ()):
                l = self.links[i]
                g[l['f']].append((l['t'], l['len'], i))
            self._graphs[road] = g
        g = self._graphs[road]
        dist, prev = {s: 0.0 for s in starts}, {}
        q = [(0.0, s) for s in starts]
        heapq.heapify(q)
        while q:
            d, u = heapq.heappop(q)
            if u in ends:
                path = []
                while u in prev:
                    u, i = prev[u]
                    path.append(i)
                return d, path[::-1]
            if d > dist[u]:
                continue
            for v, w, i in g.get(u, ()):
                if d + w < dist.get(v, 1e18):
                    dist[v] = d + w
                    prev[v] = (u, i)
                    heapq.heappush(q, (d + w, v))
        return None

    def geometry(self, link_ids):
        return unary_union([self.geoms[i] for i in link_ids])

    def named(self, nid):
        """이름 있는 노드인가 (속성변화점·지번은 이름 없음으로 본다)"""
        nm = self.nodes[nid]['name']
        return nm != '속성변화점' and not any(ch.isdigit() for ch in nm)
