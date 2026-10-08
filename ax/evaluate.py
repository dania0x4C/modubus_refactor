"""AX 유효성 수치 (정답: eval/incidents.json, AI 호출 전에 사람이 작성).

  python evaluate.py            # E1~E5, E7 (AI는 캐시 사용, 처음 한 번만 8회 호출)
  python evaluate.py --stops    # E6 정류장 매칭까지 (노선 6개, 처음 한 번 버스 API 6회)

E1 원문 해석: 규칙 파서 vs AI          E2 통제 도로 특정: 좌표만 vs 원문(AI)
E3 위치 자동 검증·등급                 E4 영향 정류장·외부 호출 수
E5 비용·시간                           E6 정류장 → 도로 링크 매칭 (공식 거리로 검증)
E7 사용자 요청 때 추가 지연
"""
import argparse
import json
import re
import statistics
import time
from collections import Counter

from shapely.geometry import Point

import apis
from config import ROOT
from extract import ai_extract, cached_usage, crosscheck, postprocess, rule_extract
from locate import locate_incident
from review import apply_crosscheck
from network import Network, acc_to_tm, wgs_to_tm
from stops import affected_stops

HAIKU_PRICE = (1.0, 5.0)  # 달러 / 100만 토큰 (입력, 출력), Claude Haiku 4.5
FIELDS = ['road', 'start', 'end', 'point', 'direction', 'closure']
NAMES = {'road': '도로', 'start': '시작', 'end': '끝', 'point': '지점', 'direction': '방향', 'closure': '전면/차로'}


def norm(s):
    return re.sub(r'(교차로|\s)', '', s or '')


def same(a, b):
    a, b = norm(a), norm(b)
    return a == b or bool(a and b and (a in b or b in a))


def score_extraction(pred, answer):
    """정답 구간마다 가장 비슷한 예측 구간과 필드별 비교"""
    res = Counter()
    for a in answer:
        g = max(pred, key=lambda s: same(s['road'], a['road']) * 2 + same(s['start'], a['start']) + same(s['end'], a['end']), default=None)
        for f in FIELDS:
            if g is None:
                ok = False
            elif f in ('direction', 'closure'):
                ok = g[f] == a[f]
            elif a[f] is None:
                ok = not g[f]
            else:
                ok = same(g[f], a[f])
            res[f] += ok
        res['all'] += g is not None and all(
            (g[f] == a[f]) if f in ('direction', 'closure') else ((not g[f]) if a[f] is None else same(g[f], a[f])) for f in FIELDS)
    res['count_ok'] = len(pred) == len(answer)
    return res


def pct(a, b):
    return f'{a}/{b} ({a * 100 / b:.0f}%)' if b else '0/0'


def main(do_stops):
    data = json.load(open(ROOT / 'eval' / 'incidents.json'))['items']
    net = Network()
    R = {}
    nseg = sum(len(i['answer_segments']) for i in data)

    # E1 원문 해석
    e1 = {'rule': Counter(), 'ai_raw': Counter(), 'ai': Counter()}
    ai_out = {}
    for it in data:
        text = it['incident']['acc_info']
        raw, _ = ai_extract(text, raw=True)
        ai_out[it['incident']['acc_id']] = postprocess(raw, text)
        for k, pred in (('rule', rule_extract(text)), ('ai_raw', raw), ('ai', ai_out[it['incident']['acc_id']])):
            e1[k] += score_extraction([s.model_dump() for s in pred], it['answer_segments'])
    R['E1'] = {k: {**{NAMES[f]: pct(v[f], nseg) for f in FIELDS}, '구간 전체 정확': pct(v['all'], nseg),
                   '구간 개수 정확(건)': pct(v['count_ok'], len(data))} for k, v in e1.items()}

    # E2 통제 도로 특정: 공식 좌표에서 가장 가까운 도로 vs AI가 원문에서 읽은 도로
    coord_ok = text_ok = 0
    for it in data:
        pt = acc_to_tm(it['incident']['grs80tm_x'], it['incident']['grs80tm_y'])
        nearest = net.links[net.near_links(pt, 200)[0][1]]['road']
        coord_ok += nearest in it['answer_roads']
        text_ok += any(s.road in it['answer_roads'] for s in ai_out[it['incident']['acc_id']])
    R['E2'] = {'좌표만(가장 가까운 도로)': pct(coord_ok, len(data)), '원문 해석(AI)': pct(text_ok, len(data)),
               '좌표만으로 알 수 없는 것': '구간 범위(시작~끝), 방향, 전면/차로'}

    # E3 위치 자동 검증 (AI 정리 결과 → 코드 검증)
    grades, checks, how = Counter(), Counter(), Counter()
    located = []
    for it in data:
        inc = it['incident']
        loc = locate_incident(net, inc, ai_out[inc['acc_id']])
        apply_crosscheck(loc, crosscheck(inc['acc_info'], ai_out[inc['acc_id']]))
        located.append((inc, loc))
        for s in loc['segments']:
            grades[s['grade']] += 1
            for k, v in s['checks'].items():
                checks[k] += bool(v)
                checks[k + '_n'] += 1
            for e in s.get('endpoints') or []:
                how[e['how'] if e else '못 찾음'] += 1
    nl = sum(grades.values())
    R['E3'] = {'구간 수(중복 합친 뒤)': nl, '등급': dict(grades),
               '사용 가능(확정+추정)': pct(grades['확정'] + grades['추정'], nl),
               '검사 통과': {k: pct(checks[k], checks[k + '_n']) for k in ('found', 'connected', 'plausible', 'coord_near') if checks[k + '_n']},
               '끝 지명 찾은 방법': dict(how)}

    # E4 영향 정류장
    before = sum(apis.calls.values())
    stops_total, per = 0, []
    report = {'incidents': []}
    for inc, loc in located:
        for s in loc['segments']:
            if s['grade'] != '미특정':
                s['stops'] = affected_stops(net, s['links'], s.get('loose_points', ()))
                s['notice'] = '우회 추천' if s['segment']['closure'] == '전면' and s.get('kind') != '지점' else '경고만'
                stops_total += len(s['stops'])
                per.append(f"{s['segment']['road']}: " + (', '.join(st['name'] + ('(경계)' if st['kind'] == '경계' else '') for st in s['stops']) or '없음'))
        report['incidents'].append({'acc_id': inc['acc_id'], **loc})
    # 규칙 변경 비교용 상태: 통제 건·구간별 등급과 영향 정류장
    R['state'] = {f"{inc['acc_id']}|{s['segment']['road']}": {'grade': s['grade'],
                  'stops': sorted(f"{st['arsId']} {st['name']}{'(경계)' if st['kind'] == '경계' else ''}" for st in s.get('stops', [])),
                  'routes': {st['arsId']: sorted(r['no'] for r in st['routes']) for st in s.get('stops', [])}}
                  for inc, loc in located for s in loc['segments']}
    R['E4'] = {'영향 정류장 합계': stops_total, '구간별': per, '외부 호출(캐시 제외, 이번 실행)': sum(apis.calls.values()) - before}

    # E10 처음 보는 통제 (평가 규칙을 만들 때 보지 않은 데이터, 사람 정답 없음 → Opus 참고 정리와 일치율)
    hold_file = ROOT / 'eval' / 'holdout_incidents.json'
    if hold_file.exists():
        hold = json.load(open(hold_file))['items']
        agree, nref, grades, how = Counter(), 0, Counter(), Counter()
        for it in hold:
            inc = it['incident']
            segs = ai_extract(inc['acc_info'])[0]
            ref = it.get('reference_segments') or []
            sc = score_extraction([x.model_dump() for x in segs], ref)
            for f in FIELDS:
                agree[f] += sc[f]
            nref += len(ref)
            loc = locate_incident(net, inc, segs)
            apply_crosscheck(loc, crosscheck(inc['acc_info'], segs))
            for sg in loc['segments']:
                g = '버스 무관' if sg.get('bus_free') else sg['grade']
                grades[g] += 1
                for e in sg.get('endpoints') or []:
                    how[e['how'] if e else '못 찾음'] += 1
                key = f"H{inc['acc_id']}|{sg['segment']['road']}|{sg['segment']['start']}"
                st = affected_stops(net, sg['links'], sg.get('loose_points', ())) if sg['grade'] != '미특정' else []
                R['state'][key] = {'grade': g, 'stops': sorted(f"{x['arsId']} {x['name']}{'(경계)' if x['kind'] == '경계' else ''}" for x in st),
                                   'routes': {x['arsId']: sorted(r['no'] for r in x['routes']) for x in st}}
        n = sum(grades.values())
        usable = grades['확정'] + grades['추정']
        R['E10'] = {'통제': len(hold), '구간': n, '등급': dict(grades),
                    '사용 가능(확정+추정)': pct(usable, n), '도시고속도로(버스 무관) 제외 사용 가능': pct(usable, n - grades['버스 무관']),
                    'Opus 참고 정리와 일치': {NAMES[f]: pct(agree[f], nref) for f in FIELDS},
                    '끝 지명 찾은 방법': dict(how)}

    # E5 비용·시간 (AI 호출 기록)
    us = [u for u in (cached_usage(it['incident']['acc_info']) for it in data) if u]
    tin, tout = sum(u['input'] for u in us), sum(u['output'] for u in us)
    per_inc = (tin * HAIKU_PRICE[0] + tout * HAIKU_PRICE[1]) / 1e6 / len(us)
    R['E5'] = {'AI 호출': len(us), '건당 토큰(입력/출력)': f'{tin // len(us)}/{tout // len(us)}',
               '건당 비용(달러)': round(per_inc, 5), '건당 시간(초, 중앙값)': statistics.median(u['sec'] for u in us),
               '하루 33건(10/5 오전 관측 최대) 기준 월 비용(달러)': round(per_inc * 33 * 30, 2),
               '참고': '여러 날 이어지는 통제는 원문이 같으면 캐시로 다시 부르지 않아 실제는 더 적음'}

    # E7 사용자 요청 때 추가 지연: ODsay 후보 10개 × 영향 정류장 대조
    sample = ROOT / 'data' / 'odsay-sample.json'
    if sample.exists():
        from route_check import build_index, check_plans
        idx = build_index(report)
        od = json.load(open(sample))
        t = time.perf_counter()
        for _ in range(1000):
            plans = check_plans(od, idx)
        ms = (time.perf_counter() - t)
        R['E7'] = {'후보 10개 판정 1회(ms)': round(ms, 3), '예시(시청→서울대병원 실제 응답)': [
            f"후보{p['index']}: {p['level']}" + (f" ({', '.join(h['stop'] + ' ' + h['role'] for h in p['hits'])})" if p['hits'] else '') for p in plans]}

    # E6 정류장 → 도로 링크 매칭
    if do_stops:
        from stop_match import hmm_match, nearest_rule, verify
        ROUTES = {'342': '124000038', '172': '100100037', '472': '100100075', '7016': '100100447', '종로09': '100900003', '101': '100100006'}
        tot = Counter()
        rows = {}
        for no, rid in ROUTES.items():
            seq = apis.route_stations(rid)
            m = hmm_match(net, seq)
            ok, bad, unk = verify(net, seq, m)
            near = nearest_rule(net, seq)
            both = [i for i in m if i in near]
            same_link = sum(m[i] == near[i] for i in both)
            same_road = sum(net.links[m[i]]['road'] == net.links[near[i]]['road'] and _same_dir(net, m[i], near[i], seq[i]) for i in both)
            rows[no] = f'정류장 {len(seq)}, 매칭 {len(m)}, 공식 거리 일치 {pct(ok, ok + bad)}'
            for k, v in (('stops', len(seq)), ('matched', len(m)), ('ok', ok), ('bad', bad), ('unk', unk), ('both', len(both)), ('link', same_link), ('road', same_road)):
                tot[k] += v
        R['E6'] = {'노선별': rows, 'HMM 매칭률': pct(tot['matched'], tot['stops']), 'HMM 공식 거리 일치': pct(tot['ok'], tot['ok'] + tot['bad']),
                   '검증 불가(단지 내부 도로 등)': tot['unk'],
                   '영향 정류장 규칙(가장 가까운 링크) vs HMM': {'같은 링크': pct(tot['link'], tot['both']), '같은 도로·같은 방향': pct(tot['road'], tot['both'])}}

    R['외부 호출 합계(이번 실행, 캐시 제외)'] = dict(apis.calls)
    print(json.dumps({k: v for k, v in R.items() if k != 'state'}, ensure_ascii=False, indent=1))
    out = ROOT / 'eval' / 'results.json'
    if out.exists():
        print_diff(json.loads(out.read_text()), R)
    out.write_text(json.dumps(R, ensure_ascii=False, indent=1))


def print_diff(old, new):
    """규칙을 바꿨을 때 전체에서 무엇이 새로 생기고 빠졌는지 (한 곳만 보고 고치지 않기 위해)"""
    lines = []
    for k in ('E1', 'E2', 'E3', 'E6', 'E10'):
        if k in old and k in new and old[k] != new[k]:
            lines.append(f'  {k} 바뀜: {json.dumps(old[k], ensure_ascii=False)} → {json.dumps(new[k], ensure_ascii=False)}')
    a, b = old.get('state', {}), new.get('state', {})
    for key in sorted(set(a) | set(b)):
        o, n = a.get(key, {'grade': '-', 'stops': []}), b.get(key, {'grade': '-', 'stops': []})
        if o['grade'] != n['grade']:
            lines.append(f"  {key} 등급 {o['grade']} → {n['grade']}")
        add, rem = sorted(set(n['stops']) - set(o['stops'])), sorted(set(o['stops']) - set(n['stops']))
        if add:
            lines.append(f'  {key} 정류장 추가: {add}')
        if rem:
            lines.append(f'  {key} 정류장 빠짐: {rem}')
        for ars in sorted(set(o.get('routes', {})) & set(n.get('routes', {}))):
            gone = sorted(set(o['routes'][ars]) - set(n['routes'][ars]))
            if gone:
                lines.append(f'  {key} 정류장 {ars} 노선 빠짐: {gone}')
    print('\n[직전 실행과 비교]\n' + ('\n'.join(lines) if lines else '  변화 없음'))


def _same_dir(net, a, b, stop):
    import math
    p = Point(wgs_to_tm(stop['gpsX'], stop['gpsY']))

    def bearing(i):
        g = net.geoms[i]
        d = g.project(p)
        u, v = g.interpolate(max(0, d - 10)), g.interpolate(min(g.length, d + 10))
        return math.degrees(math.atan2(v.x - u.x, v.y - u.y)) % 360
    return abs((bearing(a) - bearing(b) + 180) % 360 - 180) < 60


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--stops', action='store_true')
    main(ap.parse_args().stops)
