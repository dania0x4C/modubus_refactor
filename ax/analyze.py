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
from extract import ai_extract
from locate import locate_incident
from network import Network
from stops import affected_stops


def run(incidents, do_observe=False, snapshots=3, interval=120, log=print):
    net = Network()
    report = {'started': datetime.datetime.now().isoformat(timespec='seconds'), 'incidents': [], 'ai_tokens': {'input': 0, 'output': 0}}
    for inc in incidents:
        segs, usage = ai_extract(inc['acc_info'])
        if usage:
            report['ai_tokens']['input'] += usage['input']
            report['ai_tokens']['output'] += usage['output']
        loc = locate_incident(net, inc, segs)
        item = {'acc_id': inc['acc_id'], 'acc_type': inc.get('acc_type'), 'text': inc['acc_info'].strip(),
                'active_now': observe.is_active(inc), 'incident': inc, **loc}
        for s in loc['segments']:
            if s['grade'] == '미특정':
                continue
            s['stops'] = affected_stops(net, s['links'], s.get('loose_points', ()))
            s['notice'] = '우회 추천' if s['segment']['closure'] == '전면' and s.get('kind') != '지점' else '경고만'
            if do_observe and item['active_now'] and s['segment']['closure'] == '전면' and s['stops']:
                rids = sorted({r['id'] for st in s['stops'] for r in st['routes']})
                s['operation'] = observe.judge(net, s['links'], s['stops'], observe.take_snapshots(rids, snapshots, interval))
        report['incidents'].append(item)
        for s in loc['segments']:
            seg = s['segment']
            where = f"{seg['start']} → {seg['end']}" if seg['start'] else seg['point']
            stops = ', '.join(st['name'] + ('(경계)' if st['kind'] == '경계' else '') for st in s.get('stops', [])) or '-'
            log(f"[{inc['acc_id']}] {seg['road']} {where} | {seg['closure']} {seg['direction']} | {s['grade']} | 정류장: {stops}"
                + (f" | 이유: {'; '.join(s['why'])}" if s['why'] else ''))
            for no, v in s.get('operation', {}).items():
                log(f"    운행 확인 {no}번: {v['verdict']} (관측 {len(v['observations'])}건)")
    report['api_calls'] = dict(apis.calls)
    report['queued'] = queue_failures(report)
    return report


def queue_failures(report):
    """자동 검사에 걸린 건을 검수 목록(data/review_queue.json)에 쌓는다. improve.py가 여기서 개선안을 만든다."""
    from improve import failures, load_queue, save_queue
    q = load_queue()
    n = 0
    for item in report['incidents']:
        for f in failures(item):
            key = f"{item['acc_id']}|{f['road']}|{f['place']}|{f['kind']}"
            if key not in q:
                q[key] = {**f, 'acc_id': item['acc_id'], 'incident': item['incident'], 'status': '대기'}
                n += 1
    save_queue(q)
    return n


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
    a = ap.parse_args()
    incs = json.load(open(a.file)) if a.file else apis.fetch_incidents()
    if isinstance(incs, dict):  # eval/incidents.json 형식
        incs = [i['incident'] for i in incs['items']]
    rep = run(incs, a.observe, a.snapshots, a.interval)
    print('저장:', save(rep), '| 외부 호출', rep['api_calls'], '| AI 토큰', rep['ai_tokens'], '| 검수 목록 추가', rep['queued'])
    if (not a.file and not a.no_store) or a.store:
        from store import save_report
        print('DB 저장:', save_report(rep, live=not a.file, url=a.db_url), '구간')
