"""2단계: 통제 중 실제 운행 검증 (버스 위치 API는 '지금 위치'만 주므로 통제 시간에 실행해야 의미가 있다).

track (기본): 다가오는 차량을 골라 따라간다.
  1) 영향 정류장의 도착 정보(getStationByUid)로 노선별 '다음에 올 차량'과 도착 예정 시간을 받는다.
  2) 도착 예정 시간이 지날 때까지 1분마다 그 차량 위치만 조회 (판정이 끝난 노선은 그만 부른다).
  3) 차량이 정류장을 지나면 판정: 통제 구간 위에서 보임 → 통과 / 노선 경로를 벗어남 → 우회 /
     둘 다 못 봤지만 정류장 순번을 차례로 지남 → 통과(순번으로 확인) / 사라지거나 시간 안에 안 지남 → 판정 보류
  막연히 기다리는 대신 '오기로 한 차량이 실제로 어디로 갔나'를 본다 (배차간격만으로는 언제 지나갈지 모름).
  도착 정보의 우회 여부 항목(deTourAt, 의미 미확인)도 같이 기록해 실제 판정과 비교한다.

judge (예전 방식, 비교용): 정해진 시각에 몇 번 위치를 받아, 그 순간 영향 구간 근처에 있는 버스만 본다.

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


MAX_ROUTES = 15      # 구간당 따라갈 노선 상한 (호출량 제한: 영향 정류장을 많이 지나는 노선부터)
POLL = 60            # 차량 위치 조회 간격(초)
GRACE = 180          # 도착 예정 시간 뒤 더 기다리는 시간(초)
MAX_WAIT = 1200      # 한 번 확인의 최대 시간(초)


def arrivals(ars):
    """정류장 도착 정보 (노선별 1행). 실시간이라 캐시하지 않는다"""
    return apis._bus('stationinfo/getStationByUid', {'arsId': ars}, 'bus_arrival', cache=False)


def track(net, link_ids, stops, max_routes=MAX_ROUTES, poll=POLL, max_wait=MAX_WAIT, sleep=time.sleep, now=time.time):
    """구간 위 영향 정류장의 다음 차량을 따라가 노선별 판정. {노선 번호: {verdict, vehicle, stop, eta_s, deTourAt, term, track}}"""
    from collections import Counter
    seg = net.geometry(link_ids)
    on_stops = [s for s in stops if s['kind'] == '구간 위'] or stops
    count = Counter(r['id'] for s in on_stops for r in s['routes'])
    keep = {rid for rid, _ in count.most_common(max_routes)}
    names = {r['id']: r['no'] for s in on_stops for r in s['routes']}
    targets = {}   # 노선 id → 따라갈 차량 하나 (가장 먼저 오는 것)
    for st in on_stops:
        for row in arrivals(st['arsId']):
            rid = row['busRouteId']
            if rid not in keep:
                continue
            veh, eta = row.get('vehId1') or '0', int(row.get('traTime1') or 0)
            info = {'stop': st['name'], 'staOrd': int(row['staOrd']), 'deTourAt': row.get('deTourAt'), 'term': row.get('term'),
                    'arrmsg': row.get('arrmsg1')}
            if veh == '0':
                targets.setdefault(rid, {**info, 'vehicle': None, 'eta_s': None})
            elif rid not in targets or targets[rid]['vehicle'] is None or eta < targets[rid]['eta_s']:
                targets[rid] = {**info, 'vehicle': veh, 'eta_s': eta}
    out, paths, start = {}, {}, now()
    for rid, t in targets.items():
        out[names.get(rid, rid)] = {**t, 'verdict': '판정 보류', 'reason': '오는 차량 없음' if t['vehicle'] is None else '', 'track': []}
    pending = {rid for rid, t in targets.items() if t['vehicle']}
    deadline = start + min(max_wait, max((targets[r]['eta_s'] for r in pending), default=0) + GRACE)
    while pending:
        for rid in sorted(pending):
            t, o = targets[rid], out[names.get(rid, rid)]
            if rid not in paths:
                paths[rid] = LineString([wgs_to_tm(p['gpsX'], p['gpsY']) for p in apis.route_path(rid)])
            bus = next((b for b in apis.bus_positions(rid) if b['vehId'] == t['vehicle']), None)
            if bus is None:
                o['reason'] = '차량이 운행 목록에서 사라짐'
                pending.discard(rid)
                continue
            p = Point(wgs_to_tm(bus['gpsX'], bus['gpsY']))
            sect = int(bus['sectOrd'])
            d_seg, d_path = seg.distance(p), paths[rid].distance(p)
            near = t['staOrd'] - 3 <= sect <= t['staOrd'] + 1
            kind = '구간 위' if d_seg <= ON_SEGMENT and t['staOrd'] - 1 <= sect <= t['staOrd'] else ('경로 이탈' if d_path > OFF_PATH and near else '경로 위')
            o['track'].append({'t': round(now() - start), 'sectOrd': sect, 'kind': kind, 'd_seg': round(d_seg), 'd_path': round(d_path)})
            kinds = {x['kind'] for x in o['track']}
            if sect > t['staOrd']:   # 정류장을 지남 → 판정
                o['verdict'] = '통과' if '구간 위' in kinds else ('우회' if '경로 이탈' in kinds else '통과(순번으로 확인)')
                pending.discard(rid)
        if not pending or now() >= deadline:
            for rid in pending:
                out[names.get(rid, rid)]['reason'] = '시간 안에 정류장을 지나지 않음'
            break
        sleep(poll)
    return out
