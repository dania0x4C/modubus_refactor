"""1단계: 정리된 구간 → 도로 링크 + 자동 검증 + 등급.

검사 (모두 코드, AI 판단 없음)
  found      : 끝 지명을 ① 노드 이름 ② 카카오 검색으로 찾았나
  connected  : 두 끝점이 원문 도로 링크만 따라 이어지나
  plausible  : 이어진 길이가 두 끝점 직선거리의 3배+200m 이하인가 (엉뚱하게 돌아가면 의심)
  coord_near : 공식 통제 좌표(AI와 무관한 독립 근거)가 찾은 구간 300m 안인가 (통제 건 단위)
등급: 확정(모두 통과, 끝점 확실) / 추정(이어지지만 약한 근거) / 미특정(위치 못 정함, 사용자에게 안 보임)
"""
import json
import math
import re

from shapely.geometry import Point

import apis
from config import (CLUSTER_R, COORD_NEAR, KAKAO_RADIUS, NAME_SEARCH_RADIUS, POINT_R, SNAP_MAX, SNAP_SURE)
from config import ROOT
from network import tm_to_wgs, wgs_to_tm

ALIASES_FILE = ROOT / 'eval' / 'aliases.json'  # 평가 게이트를 통과해 채택된 지명 사전 (improve.py가 관리)


def load_aliases():
    return json.loads(ALIASES_FILE.read_text()) if ALIASES_FILE.exists() else []


def core(s):
    return re.sub(r'(교차로|앞|입구|\s)', '', s or '')


def find_endpoint(net, road, place, acc_pt, aliases=None):
    """끝 지명 → {'node', 'how', 'sure', ...} 또는 None.
    순서: ⓪ 지명 사전(검증을 거쳐 채택된 것) ① 노드 이름 ② 카카오"""
    q = core(place)
    if not q:
        return None
    for a in (load_aliases() if aliases is None else aliases):
        if a['road'] == road and core(a['place']) == q and a['node'] in net.nodes \
                and math.dist(net.nodes[a['node']]['pt'], acc_pt) <= NAME_SEARCH_RADIUS:
            return {'node': a['node'], 'name': net.nodes[a['node']]['name'], 'how': '지명 사전', 'sure': True}
    # ① 노드 이름: 원문 도로에 붙은 노드 중 이름이 겹치고 통제 좌표 근처
    cands = []
    for n in net.road_nodes(road):
        nm = core(net.nodes[n]['name'])
        d = math.dist(net.nodes[n]['pt'], acc_pt)
        if nm and (q in nm or nm in q) and d <= NAME_SEARCH_RADIUS:
            cands.append((d, n))
    if cands:
        n = min(cands)[1]
        return {'node': n, 'name': net.nodes[n]['name'], 'how': '노드 이름', 'sure': True}
    # ② 카카오: 통제 좌표 반경 안, 검색어가 이름에 든 결과 우선 → 원문 도로 위 노드에 붙임
    lon, lat = tm_to_wgs(*acc_pt)
    docs = apis.kakao_keyword(place, lon, lat, KAKAO_RADIUS)
    docs.sort(key=lambda d: 0 if q[:3] in d['place_name'] else 1)
    for doc in docs:
        p = wgs_to_tm(doc['x'], doc['y'])
        best = min(((math.dist(net.nodes[n]['pt'], p) + (0 if net.named(n) else 60), n) for n in net.road_nodes(road)), default=None)
        if best:
            d = math.dist(net.nodes[best[1]]['pt'], p)
            if d <= SNAP_MAX:
                return {'node': best[1], 'name': net.nodes[best[1]]['name'], 'how': '카카오', 'kakao': doc['place_name'],
                        'snap_m': round(d), 'sure': d <= SNAP_SURE and q[:3] in doc['place_name']}
    return None


def locate_segment(net, seg, acc_pt, aliases=None):
    """구간 하나 → 결과 dict (links: 통제 링크 id 목록)"""
    r = {'segment': seg.model_dump(), 'links': [], 'checks': {}, 'grade': '미특정', 'why': []}
    if seg.point and not (seg.start and seg.end):
        return _locate_point(net, seg, acc_pt, r)
    a = find_endpoint(net, seg.road, seg.start, acc_pt, aliases)
    b = find_endpoint(net, seg.road, seg.end, acc_pt, aliases)
    r['endpoints'] = [a, b]
    r['checks']['found'] = bool(a and b)
    if not (a and b):
        r['why'].append('끝 지명을 못 찾음: ' + ', '.join(p or '(원문에 없음)' for p, e in ((seg.start, a), (seg.end, b)) if not e))
        return r
    ca, cb = net.cluster(seg.road, a['node'], CLUSTER_R), net.cluster(seg.road, b['node'], CLUSTER_R)
    if ca & cb:  # 두 끝점이 같은 교차로 묶음 (아주 짧은 구간)
        cb = cb - ca or cb
    fwd = net.chain(seg.road, ca, cb)
    rev = net.chain(seg.road, cb, ca) if seg.direction != '한방향' else None
    r['checks']['connected'] = bool(fwd) and (seg.direction == '한방향' or bool(rev))
    if not fwd:
        r['why'].append('원문 도로로 두 끝점이 이어지지 않음')
        return r
    straight = math.dist(net.nodes[a['node']]['pt'], net.nodes[b['node']]['pt'])
    r['length_m'] = round(fwd[0])
    r['checks']['plausible'] = fwd[0] <= straight * 3 + 200
    r['links'] = fwd[1] + (rev[1] if rev else [])
    r['loose_points'] = [net.nodes[e['node']]['pt'] for e in (a, b) if e['how'] == '카카오']
    weak = [e['name'] for e in (a, b) if not e['sure']]
    if r['checks']['connected'] and r['checks']['plausible'] and not weak:
        r['grade'] = '확정'
    else:
        r['grade'] = '추정'
        if weak:
            r['why'].append('끝점 근거 약함: ' + ', '.join(weak))
        if not r['checks']['connected']:
            r['why'].append('양방향 중 한쪽만 이어짐')
        if not r['checks']['plausible']:
            r['why'].append('이어진 길이가 직선거리보다 지나치게 김')
    return r


def _locate_point(net, seg, acc_pt, r):
    """지점형 통제(예: '장소: 봉은교'): 구간 끝이 없으므로 공식 좌표 주변 링크를 통제 구간으로. 항상 '추정'."""
    r['kind'] = '지점'
    near = [i for d, i in net.near_links(acc_pt, POINT_R)]
    r['checks']['found'] = bool(near)
    if not near:
        r['why'].append('공식 좌표 주변에 도로 링크 없음')
        return r
    r['links'] = near
    r['grade'] = '추정'
    r['why'].append('지점형 통제: 범위를 공식 좌표 반경 60m로 가정')
    return r


def locate_incident(net, inc, segments, aliases=None):
    acc_pt = (float(inc['grs80tm_x']), float(inc['grs80tm_y']) + 100000)
    results = [locate_segment(net, s, acc_pt, aliases) for s in segments]
    results = _merge_duplicates(results)
    # 독립 대조: 공식 통제 좌표가 찾은 구간 중 하나의 근처인가 (통제 건 단위)
    located = [r for r in results if r['links']]
    near = min((net.geometry(r['links']).distance(Point(acc_pt)) for r in located), default=None)
    coord_ok = near is not None and near <= COORD_NEAR
    for r in located:
        r['checks']['coord_near'] = coord_ok
        if not coord_ok and r['grade'] == '확정':
            r['grade'] = '추정'
            r['why'].append(f'공식 좌표가 구간에서 {round(near)}m 떨어짐')
    return {'coord_dist_m': None if near is None else round(near), 'segments': results}


def _merge_duplicates(results):
    """같은 구간을 다른 말로 다시 쓴 경우(실험: 마라톤 원문) 링크가 대부분 겹치면 하나로"""
    out = []
    for r in results:
        dup = next((o for o in out if o['links'] and r['links'] and o['segment']['road'] == r['segment']['road']
                    and len(set(o['links']) & set(r['links'])) >= 0.5 * min(len(o['links']), len(r['links']))), None)
        if dup:
            dup.setdefault('merged', []).append(r['segment'])
        else:
            out.append(r)
    # 위치를 못 찾은 줄이 같은 통제 건의 같은 도로·방향·통제 종류 구간과 같으면 다시 쓴 줄로 본다
    final = []
    for r in out:
        s = r['segment']
        twin = next((o for o in out if o is not r and o['links'] and o['segment']['road'] == s['road']
                     and o['segment']['direction'] == s['direction'] and o['segment']['closure'] == s['closure']), None)
        if not r['links'] and twin:
            # 다시 쓴 줄로 보고 합치되, 위치를 못 찾은 사실은 남긴다 (개선 루프가 지명 사전으로 배울 대상)
            twin.setdefault('merged', []).append({**s, 'unlocated': True, 'why': r['why']})
        else:
            final.append(r)
    return final
