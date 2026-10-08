"""10/6 수정 검증: AI·정형 틀 대조, AI 검수자(일부러 틀리게 만든 위치를 잡는가), 시간 구조화.
정답 8건 + 처음 보는 31건을 쓴다. 결과: eval/validation_review.json

AI 검수자 시험 (검출률·오경보율)
  정상    : 실제 확정·추정 구간 그대로
  C1 범위 : 끝점을 같은 도로에서 1~3km 떨어진 이름 있는 교차로로 옮김 (노드 매칭 실수 흉내)
  C2 도로 : 통제 좌표 500m 안 다른 도로에서 이름 있는 교차로 둘 사이 (도로 이름 혼동 흉내)
  옮긴 끝점은 '카카오로 찾음'으로 표시한다. 이름 일치(노드 이름)로는 엉뚱한 교차로가 잡힐 수 없으므로, 실제 오류가 생기는 경로(카카오·사전)를 흉내 낸다.
  --live: 서울 돌발정보를 지금 1회 받아, 정답·처음 보는 39건에 없던 통제만으로 같은 시험 (검수자를 고칠 때 보지 않은 데이터)
  정류장은 검수에 쓰는 이름만 필요하므로 가벼운 규칙(통제 링크 25m 안, 가장 가까운 링크가 통제 링크)으로 뽑는다 (정상·변형 모두 같은 방법).
버스 API는 정류장 조회만, 3초 간격.
"""
import json
import math
import random
import time

import apis
from config import ROOT
from extract import ai_extract, crosscheck
from locate import locate_incident
from network import Network, acc_to_tm, tm_to_wgs, wgs_to_tm
from review import ai_review, ai_schedule
from stops import _sample_points
from shapely.geometry import Point

_g = apis._get
apis._get = lambda *a, **k: (time.sleep(2.0), _g(*a, **k))[1]  # apis 1초 + 2초
random.seed(20261006)


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f'{k}/{n} ({p * 100:.0f}%, 95% 구간 {max(0, c - h) * 100:.0f}~{min(1, c + h) * 100:.0f}%)'


def light_stops(net, links):
    closed, geom = set(links), net.geometry(links)
    out = {}
    for p in _sample_points(geom):
        for s in apis.stations_by_pos(*tm_to_wgs(p.x, p.y), 450):
            if not s['arsId'] or s['arsId'] == '0':
                continue
            pt = Point(*wgs_to_tm(s['gpsX'], s['gpsY']))
            near = net.near_links((pt.x, pt.y), 40, bus_only=True)
            if near and geom.distance(pt) <= 25 and near[0][1] in closed:
                out[s['arsId']] = {'name': s['stationNm'], 'kind': '구간 위'}
    return list(out.values())


def corrupt_range(net, s):
    """끝점을 같은 도로 1~3km 떨어진 이름 있는 교차로로"""
    road, (a, b) = s['road'], s['endpoints']
    pa = net.nodes[a['node']]['pt']
    far = [n for n in net.road_nodes(road) if net.named(n) and 1000 <= math.dist(net.nodes[n]['pt'], net.nodes[b['node']]['pt']) <= 3000]
    random.shuffle(far)
    for n in far:
        c = net.chain(road, {a['node']}, {n}) or net.chain(road, {n}, {a['node']})
        if c and c[0] > 600:
            return {**s, 'links': c[1], 'length_m': round(c[0]),
                    'endpoints': [a, {'node': n, 'name': net.nodes[n]['name'], 'how': '카카오'}]}
    return None


def corrupt_road(net, s, acc_pt):
    """근처 다른 도로의 이름 있는 교차로 둘 사이"""
    from improve import road_candidates
    for road in road_candidates(net, acc_pt):
        if road == s['road'] or not road:
            continue
        nodes = sorted((n for n in net.road_nodes(road) if net.named(n)), key=lambda n: math.dist(net.nodes[n]['pt'], acc_pt))[:6]
        for x in nodes:
            for y in nodes:
                if x != y and 200 <= math.dist(net.nodes[x]['pt'], net.nodes[y]['pt']) <= 1500:
                    c = net.chain(road, {x}, {y})
                    if c:
                        return {**s, 'road': road, 'links': c[1], 'length_m': round(c[0]),
                                'endpoints': [{'node': x, 'name': net.nodes[x]['name'], 'how': '카카오'},
                                              {'node': y, 'name': net.nodes[y]['name'], 'how': '카카오'}]}
    return None


def main(live=False):
    net = Network()
    items = [(i['incident'], i.get('answer_segments')) for i in json.load(open(ROOT / 'eval' / 'incidents.json'))['items']] + \
            [(i['incident'], None) for i in json.load(open(ROOT / 'eval' / 'holdout_incidents.json'))['items']]
    if live:
        seen = {inc['acc_id'] for inc, _ in items}
        fresh = [x for x in apis.fetch_incidents() if x['acc_id'] not in seen]
        from archive import archive
        archive(fresh)
        items = [(x, None) for x in fresh]
        (ROOT / 'eval' / 'fresh_incidents.json').write_text(json.dumps({'fetched': time.strftime('%Y-%m-%dT%H:%M:%S'), 'items': [{'incident': x} for x in fresh]},
                                                                    ensure_ascii=False, indent=1))
    R = {'데이터': f"{'새 통제(--live)' if live else '정답 8 + 처음 보는 31'} {len(items)}건", '대조 검사': {}, 'AI 검수자': {}, '시간 구조화': []}

    # 1) AI·정형 틀 대조
    tmpl = dis = fixed = 0
    fixed_rows = []
    for inc, _ in items:
        segs, _u = ai_extract(inc['acc_info'])
        raw, _u = ai_extract(inc['acc_info'], raw=True)
        cc = crosscheck(inc['acc_info'], segs, raw)
        tmpl += bool(cc['template'])
        dis += bool(cc['disagree'])
        fixed += bool(cc['code_fixed'])
        fixed_rows += [f"{inc['acc_id']} {f['road']} {f['field']}: AI {f['ai']} → {f['fixed']}" for f in cc['code_fixed']]
    R['대조 검사'] = {'통제': len(items), '정형 틀에 맞음': wilson(tmpl, len(items)), '틀과 AI(보정 후) 불일치 통제': dis,
                  '코드가 AI 답을 고친 통제': fixed, '고친 내용': fixed_rows,
                  '주의': '39건은 하루치 목록+행사 몇 건. 틀 비율은 분포 추정이 아님 (archive.py로 쌓아 다시 잰다)'}

    # 2) AI 검수자: 정상 vs 변형
    cases = []
    for inc, _ in items:
        segs, _u = ai_extract(inc['acc_info'])
        loc = locate_incident(net, inc, segs)
        acc_pt = acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y'])
        allseg = [x['segment'] for x in loc['segments']]
        for s in loc['segments']:
            s['all'] = allseg
            if s['grade'] == '미특정' or s.get('bus_free'):
                continue
            cases.append(('정상', inc, s))
            if s.get('endpoints') and all(s['endpoints']) and s['grade'] == '확정':
                for kind, fn in (('C1 범위', lambda: corrupt_range(net, s)), ('C2 도로', lambda: corrupt_road(net, s, acc_pt))):
                    c = fn()
                    if c:
                        cases.append((kind, inc, c))
    rows, stat = [], {}
    for kind, inc, s in cases:
        s = {**s, 'why': list(s['why']), 'stops': light_stops(net, s['links'])}
        grade_before = s['grade']
        r = ai_review(net, inc['acc_info'], s, acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y']), s['all'])
        st = stat.setdefault(kind, {'코드 확인(AI 안 부름)': 0, '맞음': 0, '틀림': 0, '모름': 0, '코드 불일치 판정': 0, '등급 내림(코드 또는 AI)': 0,
                                    '확정→추정': 0, '확정이던 것': 0})
        st['확정→추정'] += r['grade_changed']
        st['확정이던 것'] += grade_before == '확정'
        st[r['verdict'] if r['ai_called'] else '코드 확인(AI 안 부름)'] += 1
        st['코드 불일치 판정'] += r['code_far']
        st['등급 내림(코드 또는 AI)'] += r['applied'] or r['code_far']
        rows.append({'코드 불일치': r['code_far'], 'AI 호출': r['ai_called'], '종류': kind, 'acc_id': inc['acc_id'], '도로': s.get('road'), '끝점': [e['name'] for e in s.get('endpoints') or [] if e],
                     '정류장': [x['name'] for x in s['stops']][:8], '판정': r['verdict'], '이유': r['reason'],
                     '등급': f"{grade_before} → {s['grade']}"})
    keys = ('코드 확인(AI 안 부름)', '맞음', '틀림', '모름')
    norm_n = sum(stat.get('정상', {}).get(k, 0) for k in keys)
    bad = {k: v for k, v in stat.items() if k != '정상'}
    bad_n = sum(sum(v[k] for k in keys) for v in bad.values())
    R['AI 검수자'] = {
        '판정 분포': stat,
        '검출률(변형의 등급을 내림)': wilson(sum(v['등급 내림(코드 또는 AI)'] for v in bad.values()), bad_n),
        '종류별 검출률': {k: wilson(v['등급 내림(코드 또는 AI)'], sum(v[x] for x in keys)) for k, v in bad.items()},
        '오경보율(정상의 등급을 내림)': wilson(stat.get('정상', {}).get('등급 내림(코드 또는 AI)', 0), norm_n),
        'AI 호출 비율': wilson(sum(sum(v[x] for x in ('맞음', '틀림', '모름')) for v in stat.values()), norm_n + bad_n),
        '실제 피해(정상 확정이 추정으로 내려감)': wilson(stat.get('정상', {}).get('확정→추정', 0), stat.get('정상', {}).get('확정이던 것', 0)),
        '사례': rows}

    # 3) 시간 구조화
    for inc, _ in items:
        segs, _u = ai_extract(inc['acc_info'])
        for s in segs:
            if s.time_text:
                r = ai_schedule(inc['acc_info'], s.time_text)
                R['시간 구조화'].append({'acc_id': inc['acc_id'], 'road': s.road, 'time_text': s.time_text,
                                    '결과': r['schedule'], 'AI 원래 답': r.get('raw'), '코드 검사 문제': r['problems']})
    R['외부 호출(이번 실행)'] = dict(apis.calls)
    (ROOT / 'eval' / ('validation_review_live.json' if live else 'validation_review.json')).write_text(json.dumps(R, ensure_ascii=False, indent=1))
    print(json.dumps({k: (v if k != 'AI 검수자' else {kk: vv for kk, vv in v.items() if kk != '사례'}) for k, v in R.items() if k != '시간 구조화'},
                     ensure_ascii=False, indent=1))
    for x in R['시간 구조화']:
        print(x['acc_id'], x['road'], repr(x['time_text']), '→', json.dumps(x['결과'], ensure_ascii=False), x['코드 검사 문제'] or '')


if __name__ == '__main__':
    import sys
    main('--live' in sys.argv)
