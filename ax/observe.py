"""2단계: 통제 중 실제 운행 검증 (버스 위치 API는 '지금 위치'만 주므로 통제 시간에 실행해야 의미가 있다).

영향 노선마다 버스 위치를 몇 번 조회해, 영향 정류장 앞뒤 순번에 있는 버스의 GPS를 본다.
  구간 위  : 통제 링크에서 30m 안            → 버스가 통제 구간을 그대로 지나감
  경로 이탈: 노선 공식 경로에서 150m 넘게 벗어남 → 우회 중
노선 판정: 구간 위가 하나라도 있으면 '통과', 경로 이탈만 있으면 '우회', 둘 다 없으면 '판정 보류'.
'아예 안 감'(단축 운행)은 위치만으로 확정하기 어려워 '판정 보류'로 둔다.
"""
import datetime
import time

from shapely.geometry import LineString, Point

import apis
from network import wgs_to_tm

ON_SEGMENT = 30
OFF_PATH = 150


def is_active(inc, now=None):
    now = now or datetime.datetime.now()

    def ts(d, t):
        t = (t or '0').ljust(6, '0')[:6]
        try:
            return datetime.datetime.strptime(d + t, '%Y%m%d%H%M%S')
        except ValueError:
            return None
    a, b = ts(inc.get('occr_date', ''), inc.get('occr_time')), ts(inc.get('exp_clr_date', ''), inc.get('exp_clr_time'))
    return bool(a and b and a <= now <= b)


def take_snapshots(route_ids, n, interval):
    snaps = []
    for k in range(n):
        snaps.append({'time': datetime.datetime.now().isoformat(timespec='seconds'),
                      'routes': {rid: apis.bus_positions(rid) for rid in route_ids}})
        if k < n - 1:
            time.sleep(interval)
    return snaps


def judge(net, link_ids, stops, snapshots):
    """snapshots: [{'time', 'routes': {노선 id: [버스 위치]}}]"""
    seg = net.geometry(link_ids)
    routes = {r['id']: r['no'] for s in stops for r in s['routes']}
    ars = {s['arsId'] for s in stops}
    out = {}
    for rid, no in routes.items():
        stations = apis.route_stations(rid)
        seqs = [int(s['seq']) for s in stations if s['arsId'] in ars]
        path = LineString([wgs_to_tm(p['gpsX'], p['gpsY']) for p in apis.route_path(rid)])
        obs = []
        for snap in snapshots:
            for b in snap['routes'].get(rid, []):
                o = int(b['sectOrd'])
                if not any(q - 1 <= o <= q for q in seqs):  # 영향 정류장마다 바로 앞 구간~그 정류장 (노선이 두 번 지나도 사이 구간은 제외)
                    continue
                p = Point(wgs_to_tm(b['gpsX'], b['gpsY']))
                d_seg, d_path = seg.distance(p), path.distance(p)
                kind = '구간 위' if d_seg <= ON_SEGMENT else ('경로 이탈' if d_path > OFF_PATH else '경로 위')
                obs.append({'time': snap['time'], 'veh': b['vehId'], 'sectOrd': o, 'kind': kind,
                            'd_seg': round(d_seg), 'd_path': round(d_path)})
        kinds = {o['kind'] for o in obs}
        verdict = '통과' if '구간 위' in kinds else ('우회' if '경로 이탈' in kinds else '판정 보류')
        out[no] = {'route_id': rid, 'stop_seqs': seqs, 'verdict': verdict, 'observations': obs,
                   'reason': '' if obs else '영향 정류장 앞뒤에 관측된 버스 없음'}
    return out
