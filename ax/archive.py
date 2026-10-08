"""돌발정보 원문 보관. 분석 결과가 아니라 받은 원문 전체를 남겨, 형식 분포를 표본 몇십 건이 아니라 쌓인 데이터로 판단한다.

  data/raw/incidents.json : {acc_id: {acc_type, acc_dtype, 좌표, 기간, versions: [{text, first_seen, last_seen}], days: [날짜]}}
  원문이 바뀌면 새 version으로 남긴다 (같은 통제의 원문 수정도 데이터다). 외부 호출은 하지 않는다 (analyze.py가 받은 목록을 넘긴다).

  python archive.py      # 쌓인 원문 요약: 유형별 건수, 정형 틀 비율, 날짜별 건수
"""
import datetime
import json
from collections import Counter

from config import DATA

RAW = DATA / 'raw' / 'incidents.json'
KEEP = ('acc_type', 'acc_dtype', 'grs80tm_x', 'grs80tm_y', 'occr_date', 'occr_time', 'exp_clr_date', 'exp_clr_time', 'link_id')


def load():
    return json.loads(RAW.read_text()) if RAW.exists() else {}


def archive(incidents, now=None):
    """실시간으로 받은 돌발정보 목록 전체를 보관한다. 새로 본 통제 수를 돌려준다"""
    now = (now or datetime.datetime.now()).isoformat(timespec='seconds')
    db, new = load(), 0
    for inc in incidents:
        e = db.get(inc['acc_id'])
        if e is None:
            e = db[inc['acc_id']] = {'versions': [], 'days': []}
            new += 1
        e.update({k: inc.get(k) for k in KEEP})
        text = inc.get('acc_info', '')
        if not e['versions'] or e['versions'][-1]['text'] != text:
            e['versions'].append({'text': text, 'first_seen': now, 'last_seen': now})
        e['versions'][-1]['last_seen'] = now
        if now[:10] not in e['days']:
            e['days'].append(now[:10])
    RAW.parent.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps(db, ensure_ascii=False, indent=1))
    return new


def summary():
    from extract import template_extract
    db = load()
    days = Counter(d for e in db.values() for d in e['days'])
    types = Counter(e.get('acc_type') for e in db.values())
    tmpl = Counter(template_extract(e['versions'][-1]['text'])[0] or '비정형' for e in db.values())
    return {'통제': len(db), '수집한 날': len(days), '날짜별': dict(sorted(days.items())), '유형(acc_type)': dict(types.most_common()),
            '형식': dict(tmpl.most_common()), '원문이 바뀐 통제': sum(len(e['versions']) > 1 for e in db.values())}


if __name__ == '__main__':
    print(json.dumps(summary(), ensure_ascii=False, indent=1))
