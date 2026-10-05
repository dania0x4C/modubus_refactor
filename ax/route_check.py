"""3단계: 길찾기 후보(ODsay) × 영향 정류장 → 후보별 판정. 사용자 요청 때 서버가 하는 일은 이 조회뿐이다.
NestJS 길찾기 서비스에서는 분석 결과(영향 정류장 목록)를 읽어 같은 규칙으로 판정한다.
"""


def build_index(report):
    """분석 결과 → {정류장 번호: [영향 정보]} (미특정은 제외: 사용자에게 보이지 않음)"""
    idx = {}
    for inc in report['incidents']:
        for s in inc['segments']:
            if s['grade'] == '미특정':
                continue
            for st in s.get('stops', []):
                notice = s['notice'] if st.get('kind', '구간 위') == '구간 위' else '경고만'  # 경계 정류장은 경고만
                idx.setdefault(st['arsId'], []).append({'acc_id': inc['acc_id'], 'grade': s['grade'], 'notice': notice,
                                                        'stop': st['name'], 'road': s['segment']['road']})
    return idx


def check_plans(odsay_result, idx):
    """후보마다 버스 구간이 지나는 정류장(승차·하차·경유)을 영향 정류장과 대조.
    '우회 추천' 정류장을 지나는 후보는 뒤로, 영향 없는 후보를 앞으로 정렬."""
    plans = []
    for n, path in enumerate(odsay_result['result']['path']):
        hits = []
        for sp in path['subPath']:
            if sp.get('trafficType') != 2:  # 2 = 버스
                continue
            stations = sp['passStopList']['stations']
            for k, st in enumerate(stations):
                ars = (st.get('arsID') or '').replace('-', '')
                for info in idx.get(ars, []):
                    role = '승차' if k == 0 else ('하차' if k == len(stations) - 1 else '경유')
                    hits.append({**info, 'role': role, 'bus': [l['busNo'] for l in sp['lane']]})
        level = '우회 추천' if any(h['notice'] == '우회 추천' for h in hits) else ('경고' if hits else '정상')
        plans.append({'index': n, 'level': level, 'hits': hits})
    order = {'정상': 0, '경고': 1, '우회 추천': 2}
    return sorted(plans, key=lambda p: (order[p['level']], p['index']))
