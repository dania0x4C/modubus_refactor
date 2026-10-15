"""분석 결과 → DB (TrafficControl, TrafficControlStop). 서버(NestJS)는 이 테이블을 읽기만 한다.
같은 통제(acc_id, 구간 번호)는 같은 행을 갱신하고 처음·마지막으로 본 시각을 남긴다.
돌발정보 전체 목록으로 분석했을 때(live) 목록에서 사라진 통제는 해제 시각(cleared_at)을 기록한다.
시각은 UTC로 저장한다 (Prisma DateTime 규칙). 돌발정보 시각은 한국 시간이다.
"""
import datetime
import json
import urllib.parse

import pymysql

from config import env

GRADE = {'확정': 'CONFIRMED', '추정': 'ESTIMATED', '미특정': 'UNSPECIFIED'}
NOTICE = {'우회 추천': 'DETOUR', '경고만': 'WARNING'}
KST = datetime.timedelta(hours=9)


def connect(url=None):
    u = urllib.parse.urlparse(url or env('AX_DATABASE_URL') or env('DATABASE_URL'))
    return pymysql.connect(host=u.hostname, port=u.port or 3306, user=urllib.parse.unquote(u.username or ''),
                           password=urllib.parse.unquote(u.password or ''), database=u.path.lstrip('/'), charset='utf8mb4')


def kst_to_utc(d, t):
    t = (t or '0').ljust(6, '0')[:6]
    return datetime.datetime.strptime(d + t, '%Y%m%d%H%M%S') - KST


def _iso_kst_to_utc(iso):
    return datetime.datetime.fromisoformat(iso) - KST


def save_report(report, live, url=None):
    """report: analyze.run() 결과. 저장한 구간 수를 돌려준다."""
    now = datetime.datetime.utcnow().replace(microsecond=0)
    conn = connect(url)
    saved, seen = 0, set()
    try:
        with conn.cursor() as cur:
            for item in report['incidents']:
                inc = item['incident']
                starts, ends = kst_to_utc(inc['occr_date'], inc['occr_time']), kst_to_utc(inc['exp_clr_date'], inc['exp_clr_time'])
                seen.add(inc['acc_id'])
                if item.get('ai_failed'):
                    continue   # AI 해석 실패: 이전에 저장된 구간·정류장을 그대로 둔다 (해제하지 않음)
                for no, s in enumerate(item['segments']):
                    seg = s['segment']
                    notice = NOTICE[s.get('notice') or ('우회 추천' if seg['closure'] == '전면' and s.get('kind') != '지점' else '경고만')]
                    sch = (s.get('schedule') or {}).get('schedule')
                    op = None
                    if s.get('operation'):
                        by_route = s.get('notice_by_route') or {}
                        op = json.dumps({no: {'verdict': v['verdict'], 'notice': NOTICE.get(by_route.get(no)), 'vehicle': v.get('vehicle'),
                                              'positions': len(v.get('track', v.get('observations', []))), 'deTourAt': v.get('deTourAt')}
                                         for no, v in s['operation'].items()}, ensure_ascii=False)
                    # 운행 확인은 통제 시간에만 할 수 있으므로, 이번 실행에 없으면 예전 결과를 지우지 않는다 (COALESCE)
                    cur.execute(
                        """INSERT INTO TrafficControl (acc_id, segment_no, road, start_name, end_name, point_name, direction, closure,
                               grade, notice, reason, original_text, starts_at, ends_at, first_seen_at, last_seen_at, cleared_at,
                               time_text, schedule, operation, operation_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s,%s)
                           ON DUPLICATE KEY UPDATE road=VALUES(road), start_name=VALUES(start_name), end_name=VALUES(end_name),
                               point_name=VALUES(point_name), direction=VALUES(direction), closure=VALUES(closure), grade=VALUES(grade),
                               notice=VALUES(notice), reason=VALUES(reason), original_text=VALUES(original_text),
                               starts_at=VALUES(starts_at), ends_at=VALUES(ends_at), last_seen_at=VALUES(last_seen_at), cleared_at=NULL,
                               time_text=VALUES(time_text), schedule=VALUES(schedule),
                               operation=COALESCE(VALUES(operation), operation), operation_at=COALESCE(VALUES(operation_at), operation_at)""",
                        (inc['acc_id'], no, seg['road'], seg['start'], seg['end'], seg['point'], seg['direction'], seg['closure'],
                         GRADE[s['grade']], notice, '; '.join(s['why']) or None, inc['acc_info'].strip(), starts, ends, now, now,
                         seg.get('time_text'), json.dumps(sch, ensure_ascii=False) if sch else None, op,
                         _iso_kst_to_utc(s['operation_at']) if op else None))
                    cur.execute('SELECT id FROM TrafficControl WHERE acc_id=%s AND segment_no=%s', (inc['acc_id'], no))
                    cid = cur.fetchone()[0]
                    cur.execute('DELETE FROM TrafficControlStop WHERE control_id=%s', (cid,))
                    for st in s.get('stops', []):
                        cur.execute('INSERT INTO TrafficControlStop (control_id, ars_id, station_name, boundary, routes) VALUES (%s,%s,%s,%s,%s)',
                                    (cid, st['arsId'], st['name'], st.get('kind') == '경계', ','.join(r['no'] for r in st.get('routes', []))))
                    saved += 1
                # 원문이 바뀌어 구간 수가 줄었으면 남은 예전 구간은 해제로 본다
                cur.execute('UPDATE TrafficControl SET cleared_at=%s WHERE acc_id=%s AND segment_no>=%s AND cleared_at IS NULL',
                            (now, inc['acc_id'], len(item['segments'])))
            if live:
                # 전체 목록 기준: 이번에 안 보인 통제는 일찍 풀린 것
                ph = ','.join(['%s'] * len(seen)) or "''"
                cur.execute(f'UPDATE TrafficControl SET cleared_at=%s WHERE cleared_at IS NULL AND acc_id NOT IN ({ph})', (now, *seen))
        conn.commit()
    finally:
        conn.close()
    return saved
