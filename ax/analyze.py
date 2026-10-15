"""AX 분석 실행 (테스트할 때 수동 실행, 나중에 새벽 예약 실행).

  python analyze.py                      # 지금 진행 중인 통제를 받아 1단계(위치 검증)까지
  python analyze.py --observe            # 진행 중인 전면통제는 2단계(버스 위치로 실제 운행 확인)까지
  python analyze.py --file eval/incidents.json   # 저장된 통제 원문으로 실행 (API 1회 절약, DB에 쓰지 않음)
  python analyze.py --no-store           # DB에 쓰지 않고 결과 파일만
  python analyze.py --db-url mysql://...  # 다른 DB에 쓰기 (기본: .env의 AX_DATABASE_URL, 없으면 DATABASE_URL)

결과: out/report-<시각>.json (통제 건별 구간·검사·등급·영향 정류장·노선, 외부 호출 수)
"""
import argparse
import datetime
import json

import apis
import observe
from config import OUT
from extract import ai_extract, crosscheck, extract
from locate import locate_incident
from network import acc_to_tm
from review import ai_review, ai_schedule, apply_crosscheck
from network import Network
from stops import affected_stops


def notice_of(s):
    """승객 안내 등급. 기본은 통제 종류(전면이면 우회 추천), 2단계 운행 판정이 있으면 노선별로 그 결과가 우선한다.
    노선별 결과: {노선 번호: '우회 추천'|'경고만'} — 버스가 통제 구간을 그대로 지나갔으면(통과) 경고만, 벗어났으면(우회) 우회 추천"""
    base = '우회 추천' if s['segment']['closure'] == '전면' and s.get('kind') != '지점' else '경고만'
    per_route = {no: {'통과': '경고만', '통과(순번으로 확인)': '경고만', '우회': '우회 추천'}[v['verdict']]
                 for no, v in (s.get('operation') or {}).items() if v['verdict'] in ('통과', '통과(순번으로 확인)', '우회')}
    return base, per_route


def run(incidents, do_observe=False, snapshots=3, interval=120, log=print, review=True):
    net = Network()
    report = {'started': datetime.datetime.now().isoformat(timespec='seconds'), 'incidents': [], 'ai_tokens': {'input': 0, 'output': 0},
              'new_format_candidates': []}

    def add_usage(u):
        if u:
            report['ai_tokens']['input'] += u['input']
            report['ai_tokens']['output'] += u['output']

    for inc in incidents:
        text = inc['acc_info']
        # 규칙 우선: 정형 틀 → 넓힌 규칙 → AI (규칙이 읽은 문장은 AI를 부르지 않는다)
        segs, usage, source = extract(text)
        add_usage(usage)
        report.setdefault('extract_source', {}).setdefault(source.split(':')[0], 0)
        report['extract_source'][source.split(':')[0]] += 1
        if source.startswith('AI 실패'):
            # 규칙이 못 읽고 AI도 실패: 이번엔 건너뛰고, 저장 단계에서 이전 결과를 그대로 둔다(해제로 처리하지 않음). 캐시가 없으니 다음 실행에서 다시 시도
            log(f"[{inc['acc_id']}] AI 해석 실패로 건너뜀(이전 결과 유지): {source[8:80]}")
            report.setdefault('ai_failed', []).append({'acc_id': inc['acc_id'], 'text': text.strip()})
            report['incidents'].append({'acc_id': inc['acc_id'], 'incident': inc, 'ai_failed': True, 'segments': [], 'text': text.strip()})
            continue
        if source == 'AI':
            raw, _ = ai_extract(text, raw=True)  # 캐시: 보정 전 AI 답 (무엇을 코드가 고쳤는지 기록용)
            cc = crosscheck(text, segs, raw)
        else:
            cc = {'template': source, 'disagree': [], 'code_fixed': []}
        loc = locate_incident(net, inc, segs)
        apply_crosscheck(loc, cc)
        item = {'acc_id': inc['acc_id'], 'acc_type': inc.get('acc_type'), 'text': text.strip(),
                'active_now': observe.is_active(inc), 'incident': inc, 'crosscheck': cc, 'extract_source': source, **loc}
        for s in loc['segments']:
            if s['grade'] == '미특정':
                continue
            s['stops'] = affected_stops(net, s['links'], s.get('loose_points', ()))
            # 끝점 코드 검사는 항상, AI 대조는 review=True일 때만
            s['review'] = ai_review(net, text, s, acc_to_tm(inc['grs80tm_x'], inc['grs80tm_y']), [x['segment'] for x in loc['segments']], use_ai=review)
            add_usage(s['review'].pop('usage'))
            sch = ai_schedule(text, s['segment']['time_text'])
            add_usage(sch.pop('usage', None))
            s['schedule'] = sch
            if do_observe and item['active_now'] and s['segment']['closure'] == '전면' and s['stops']:
                # 다가오는 차량을 따라가 노선별 판정 (전면통제만: 차로 통제는 버스가 원래 지나가고 안내도 바뀌지 않음)
                s['operation'] = observe.track(net, s['links'], s['stops'])
                s['operation_at'] = datetime.datetime.now().isoformat(timespec='seconds')
            s['notice'], s['notice_by_route'] = notice_of(s)
        # 처음 보는 형식 후보: 정형 틀에 안 맞고, 위치 검증도 약하게 끝난 통제 (쌓이면 형식별로 묶어 사람이 규칙·예시를 정한다)
        if not cc['template'] and any(s['grade'] != '확정' and not s.get('bus_free') for s in loc['segments']):
            report['new_format_candidates'].append({'acc_id': inc['acc_id'], 'acc_type': inc.get('acc_type'), 'text': text.strip()})
        report['incidents'].append(item)
        for s in loc['segments']:
            seg = s['segment']
            where = f"{seg['start']} → {seg['end']}" if seg['start'] else seg['point']
            stops = ', '.join(st['name'] + ('(경계)' if st['kind'] == '경계' else '') for st in s.get('stops', [])) or '-'
            log(f"[{inc['acc_id']}] {seg['road']} {where} | {seg['closure']} {seg['direction']} | {s['grade']} | 정류장: {stops}"
                + (f" | 이유: {'; '.join(s['why'])}" if s['why'] else ''))
            for no, v in s.get('operation', {}).items():
                log(f"    운행 확인 {no}번: {v['verdict']} (차량 {v.get('vehicle')}, 위치 {len(v.get('track', []))}회) {v.get('reason', '')}")
    report['api_calls'] = dict(apis.calls)
    report['pending'] = queue_failures(report)
    report['queued'] = len(report['pending'])
    return report


def queue_failures(report):
    """자동 검사에 걸린 건을 검수 목록(data/review_queue.json)에 쌓는다.
    이번 분석에서 더 이상 실패하지 않는 예전 대기 건은 '해결됨'으로 바꾼다 (규칙이 추가돼 규칙만으로 풀린 것).
    돌려주는 값: 이번 분석의 대기 건 키 목록"""
    from improve import failures, load_queue, save_queue
    q = load_queue()
    current, pending = set(), []
    for item in report['incidents']:
        for f in failures(item):
            key = f"{item['acc_id']}|{f['road']}|{f['place']}|{f['kind']}"
            current.add(key)
            q.setdefault(key, {**f, 'acc_id': item['acc_id'], 'incident': item['incident'], 'status': '대기'})
            if q[key]['status'] == '대기':
                pending.append(key)
    ids = {item['acc_id'] for item in report['incidents'] if not item.get('ai_failed')}   # 실패한 건은 '해결됨'으로 바꾸지 않는다
    report['resolved_by_rules'] = 0
    for key, v in q.items():
        if v['acc_id'] in ids and key not in current and v['status'] in ('대기', '보류(사람 확인)'):
            if v['status'] != '해결됨':
                report['resolved_by_rules'] += 1
            v['status'] = '해결됨'
    save_queue(q)
    return pending


def save(report):
    OUT.mkdir(exist_ok=True)
    path = OUT / f"report-{datetime.datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=list))
    return path


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--file')
    ap.add_argument('--observe', action='store_true')
    ap.add_argument('--snapshots', type=int, default=3)
    ap.add_argument('--interval', type=int, default=120)
    ap.add_argument('--no-store', action='store_true')
    ap.add_argument('--store', action='store_true', help='--file 실행에서도 DB에 쓴다 (시험용)')
    ap.add_argument('--db-url')
    ap.add_argument('--no-review', action='store_true', help='AI 검수자를 부르지 않는다')
    ap.add_argument('--no-improve', action='store_true', help='실패가 나와도 Claude 개선 루프를 부르지 않는다')
    ap.add_argument('--improve-max', type=int, default=5, help='한 번 분석에서 Claude에게 맡길 실패 최대 건수')
    a = ap.parse_args()
    incs = json.load(open(a.file)) if a.file else apis.fetch_incidents()
    if not a.file:
        from archive import archive
        print('원문 보관: 새 통제', archive(incs), '건')
    if isinstance(incs, dict):  # eval/incidents.json 형식
        incs = [i['incident'] for i in incs['items']]
    rep = run(incs, a.observe, a.snapshots, a.interval, review=not a.no_review)
    print('저장:', save(rep), '| 외부 호출', rep['api_calls'], '| AI 토큰', rep['ai_tokens'], '| 규칙으로 못 푼 건', rep['queued'],
          '| 해석 담당', rep.get('extract_source'))
    if rep.get('ai_failed'):
        print(f"AI 해석 실패 {len(rep['ai_failed'])}건: 이전 저장 결과를 유지했습니다. API 크레딧·한도를 확인하세요 (다음 실행에서 다시 시도)")
    if rep['pending'] and not a.no_improve:
        # 규칙(지명 사전·도로 이름 별칭·노드 이름·카카오)으로 못 푼 건만 Claude에게 넘긴다.
        # 채택된 개선은 규칙에 추가되고, 다음부터는 Claude 없이 규칙만으로 풀린다.
        from improve import main as improve
        import anthropic
        try:
            res = improve(False, a.improve_max, keys=set(rep['pending']))
        except (anthropic.APIError, RuntimeError) as e:   # 크레딧 부족 등: 개선은 다음 실행으로 미룬다
            print(f'Claude 개선 루프 건너뜀(AI 호출 실패): {str(e)[:100]}')
            res = {'채택': 0}
        print('Claude 개선 루프:', res)
        if res['채택']:
            rep = run(incs, False, a.snapshots, a.interval, log=lambda *_: None, review=not a.no_review)
            rep['improve'] = res
            print('규칙 추가 후 다시 분석:', save(rep), '| 남은 실패', rep['queued'])
    if (not a.file and not a.no_store) or a.store:
        from store import save_report
        import pymysql
        try:
            print('DB 저장:', save_report(rep, live=not a.file, url=a.db_url), '구간')
        except pymysql.err.OperationalError as e:
            # 분석 결과는 위 보고서 파일에 이미 있다. DB가 꺼져 있으면 저장만 건너뛴다
            print(f'DB 저장 실패: DB에 연결할 수 없습니다 ({e.args[0]}). Docker(DB)를 켜고 다시 실행하거나, DB 없이 돌리려면 --no-store를 붙이세요.'
                  ' 분석 결과는 보고서 파일에 저장돼 있습니다.')
