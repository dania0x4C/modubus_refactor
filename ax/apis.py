"""외부 공식 API 호출. 응답은 data/cache에 저장해 같은 요청을 다시 보내지 않는다.
실시간 값(돌발정보 목록, 버스 위치)만 캐시하지 않는다. 호출 사이 1초 간격, 오류 응답이면 예외로 중단.
"""
import hashlib
import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter

from config import CACHE, env

calls = Counter()  # 이번 실행의 외부 호출 수 (보고서에 기록)
_last = [0.0]


class ApiError(RuntimeError):
    pass


def _get(url, headers=None, kind=''):
    wait = 1.0 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    calls[kind] += 1
    req = urllib.request.Request(url, headers=headers or {})
    return urllib.request.urlopen(req, timeout=20).read()


def _cached(kind, key, fetch):
    path = CACHE / kind / (hashlib.sha1(key.encode()).hexdigest()[:16] + '.json')
    if path.exists():
        return json.loads(path.read_text())
    data = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False))
    return data


# ---- 서울 열린데이터광장 돌발정보 (XML만 동작) ----
def fetch_incidents():
    key = env('SEOUL_OPEN_API_KEY')
    raw = _get(f'http://openapi.seoul.go.kr:8088/{key}/xml/AccInfo/1/1000/', kind='seoul_acc')
    root = ET.fromstring(raw)
    code = root.findtext('RESULT/CODE')
    if code not in ('INFO-000', 'INFO-200'):  # INFO-200: 데이터 없음
        raise ApiError(f'돌발정보 오류 {code}: {root.findtext("RESULT/MESSAGE")}')
    return [{c.tag: (c.text or '') for c in row} for row in root.iter('row')]


# ---- 서울 버스 API ----
def _bus(path, params, kind, cache=True):
    params = dict(params, serviceKey='__KEY__', resultType='json')
    url = f'http://ws.bus.go.kr/api/rest/{path}?' + urllib.parse.urlencode(params).replace('__KEY__', env('BUS_API_KEY'))

    def fetch():
        d = json.loads(_get(url, kind=kind))
        h = d['msgHeader']
        if h['headerCd'] not in ('0', '4'):  # 4: 결과 없음
            raise ApiError(f'버스 API {path} 오류 {h["headerCd"]}: {h["headerMsg"]}')
        return d['msgBody']['itemList'] or []

    return _cached(kind, json.dumps(params, sort_keys=True), fetch) if cache else fetch()


def stations_by_pos(lon, lat, radius):
    return _bus('stationinfo/getStationByPos', {'tmX': f'{lon:.6f}', 'tmY': f'{lat:.6f}', 'radius': int(radius)}, 'bus_station_pos')


def routes_by_station(ars_id):
    return _bus('stationinfo/getRouteByStation', {'arsId': ars_id}, 'bus_route_by_station')


def route_stations(route_id):
    return _bus('busRouteInfo/getStaionByRoute', {'busRouteId': route_id}, 'bus_route_stations')


def route_path(route_id):
    return _bus('busRouteInfo/getRoutePath', {'busRouteId': route_id}, 'bus_route_path')


def bus_positions(route_id):
    return _bus('buspos/getBusPosByRtid', {'busRouteId': route_id}, 'bus_positions', cache=False)


# ---- 카카오 키워드 검색 ----
def kakao_keyword(query, lon, lat, radius):
    qs = urllib.parse.urlencode({'query': query, 'x': f'{lon:.6f}', 'y': f'{lat:.6f}', 'radius': radius, 'sort': 'distance'})
    return _cached('kakao', qs, lambda: json.loads(_get(f'https://dapi.kakao.com/v2/local/search/keyword.json?{qs}',
                                                        {'Authorization': f'KakaoAK {env("KAKAO_REST_API_KEY")}'}, 'kakao'))['documents'][:5])
