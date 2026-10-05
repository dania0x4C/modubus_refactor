"""구역 평가: 시청·광화문 일대(청계광장 중심 반경 800m)를 지나는 노선 전체로 정류장 → 도로 링크 매칭을 검증.
통제가 가장 잦은 도심(광화문광장·서울광장 집회, 청계천 차 없는 거리, 소공로 공사)이라 평가 구역으로 정했다.

  python region_eval.py        # 처음 한 번 버스 API 약 (정류장 수 + 노선 수 + 1)회, 이후 캐시

지표
  매칭률            : 서울 도로망 안 정류장 중 링크를 붙인 비율
  공식 거리 일치     : 붙인 링크로 계산한 정류장 간 거리 vs 서울시 공식 fullSectDist (매칭에 쓰지 않은 독립 근거)
  영향 정류장 규칙   : 실제 분석에 쓰는 '가장 가까운 링크' 규칙이 HMM과 같은 도로·같은 방향인 비율
  모두 노선 전체 기준과 구역 안 정류장 기준을 따로 낸다.
"""
import json
import math
import time
from collections import Counter, defaultdict

import apis
from config import ROOT
from evaluate import _same_dir
from network import Network, wgs_to_tm
from stop_match import hmm_match, nearest_rule, verify, _path_len
from shapely.geometry import Point

CENTER = (126.97765, 37.56915)  # 청계광장
RADIUS = 800
ROUTE_TYPE = {'1': '공항', '2': '마을', '3': '간선', '4': '지선', '5': '순환', '6': '광역', '7': '인천', '8': '경기', '0': '공용'}


def pct(a, b):
    return f'{a}/{b} ({a * 100 / b:.1f}%)' if b else '0/0'


def main():
    t0 = time.time()
    net = Network()
    c = wgs_to_tm(*CENTER)
    stops = [s for s in apis.stations_by_pos(CENTER[0], CENTER[1], RADIUS)
             if s['arsId'] and s['arsId'] != '0' and math.dist(c, wgs_to_tm(s['gpsX'], s['gpsY'])) <= RADIUS]
    region_ars = {s['arsId'] for s in stops}
    routes = {}
    for s in stops:
        for r in apis.routes_by_station(s['arsId']):
            routes[r['busRouteId']] = (r['busRouteNm'], ROUTE_TYPE.get(str(r.get('busRouteType')), '기타'))
    print(f'구역 정류장 {len(stops)}곳, 지나는 노선 {len(routes)}개 (외부 호출 {dict(apis.calls)})')

    tot, reg, by_type = Counter(), Counter(), defaultdict(Counter)
    pax, uniq = Counter(), {}  # 승객 정류장만(미정차 제외) / 고유 구간(같은 정류장 쌍은 한 번만)
    bad_rows = []
    for rid, (no, typ) in sorted(routes.items(), key=lambda x: x[1]):
        seq = apis.route_stations(rid)
        if len(seq) < 2:
            continue
        m = hmm_match(net, seq)
        near = nearest_rule(net, seq)
        P = [wgs_to_tm(s['gpsX'], s['gpsY']) for s in seq]
        for i in range(len(seq)):
            inside = seq[i]['arsId'] in region_ars
            # 서울 도로망 밖(경기·인천 구간)은 평가에서 뺀다
            if not net.near_links(P[i], 200):
                tot['outside'] += 1
                continue
            for C in (tot, by_type[typ]) + ((reg,) if inside else ()):
                C['stops'] += 1
                C['matched'] += i in m
                if i in m and i in near:
                    C['rule_n'] += 1
                    C['rule_ok'] += net.links[m[i]]['road'] == net.links[near[i]]['road'] and _same_dir(net, m[i], near[i], seq[i])
            # 연속 정류장 쌍: 공식 거리 일치 (도착 정류장이 구역 안이면 구역 지표에도)
            if i == 0 or i - 1 not in m or i not in m:
                continue
            official = float(seq[i]['fullSectDist'])
            la, lb = m[i - 1], m[i]
            pl = _path_len(net, la, net.geoms[la].project(Point(P[i - 1])), lb, net.geoms[lb].project(Point(P[i])), official * 3 + 500)
            if pl is None or (pl > official * 2 and net.links[la]['road'] == net.links[lb]['road'] == ''):
                kind = 'unk'
            elif abs(pl - official) <= max(80, 0.25 * official):
                kind = 'ok'
            else:
                kind = 'bad'
            for C in (tot, by_type[typ]) + ((reg,) if inside else ()):
                C[kind] += 1
            nonstop = any(x['arsId'] in ('', '0') or '미정차' in x['stationNm'] for x in (seq[i - 1], seq[i]))
            if not nonstop:
                pax[kind] += 1
                uniq[(seq[i - 1]['arsId'], seq[i]['arsId'])] = kind
            if kind == 'bad' and inside:
                bad_rows.append(f"{no} {seq[i - 1]['stationNm']} → {seq[i]['stationNm']}: 공식 {official:.0f}m, 도로망 {pl:.0f}m"
                                + (' (도로망이 더 짧음: 노선이 최단 경로가 아닌 길로 돎)' if pl < official else ' (도로망이 더 김: 매칭 오류 후보)'))

    def summary(C):
        return {'정류장': C['stops'], '매칭률': pct(C['matched'], C['stops']), '공식 거리 일치': pct(C['ok'], C['ok'] + C['bad']),
                '검증 불가': C['unk'], '영향 정류장 규칙 = HMM(같은 도로·방향)': pct(C['rule_ok'], C['rule_n'])}
    longer = sum('매칭 오류 후보' in r for r in bad_rows)
    R = {'구역': f'청계광장 중심 반경 {RADIUS}m', '구역 정류장': len(stops), '노선': len(routes),
         '노선 유형': dict(Counter(t for _, t in routes.values())),
         '노선 전체 기준': summary(tot), '서울 밖 정류장(제외)': tot['outside'],
         '구역 안 정류장 기준': summary(reg),
         '승객 정류장 구간만(미정차 제외) 공식 거리 일치': pct(pax['ok'], pax['ok'] + pax['bad']),
         '고유 구간(중복 노선 제거, 미정차 제외) 공식 거리 일치': pct(sum(v == 'ok' for v in uniq.values()), sum(v in ('ok', 'bad') for v in uniq.values())),
         '유형별(노선 전체 기준)': {t: summary(C) for t, C in sorted(by_type.items())},
         '구역 안 불일치': {'합계': len(bad_rows), '도로망이 더 짧음(검사 한계)': len(bad_rows) - longer, '도로망이 더 김(매칭 오류 후보)': longer,
                       '목록': bad_rows},
         '외부 호출(이번 실행, 캐시 제외)': dict(apis.calls), '계산 시간(초)': round(time.time() - t0)}
    print(json.dumps(R, ensure_ascii=False, indent=1))
    (ROOT / 'eval' / 'region_results.json').write_text(json.dumps(R, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
