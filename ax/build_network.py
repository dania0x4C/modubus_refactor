"""국가 표준 노드링크(국가교통정보센터 배포 shp)에서 서울 링크·노드만 뽑아 data/에 저장.
사용: python build_network.py <MOCT_LINK.shp와 MOCT_NODE.shp가 있는 폴더>
서울 판별: 링크·노드 ID 앞 3자리 100~124 (서울 권역 코드).
"""
import pickle
import sys
from pathlib import Path

import shapefile

from config import DATA


def seoul(i):
    return i[:3].isdigit() and 100 <= int(i[:3]) <= 124


def main(src):
    src = Path(src)
    links = {}
    for sr in shapefile.Reader(str(src / 'MOCT_LINK.shp'), encoding='cp949').iterShapeRecords():
        r = sr.record
        if seoul(r['LINK_ID']):
            links[r['LINK_ID']] = {'f': r['F_NODE'], 't': r['T_NODE'], 'road': r['ROAD_NAME'], 'lanes': r['LANES'],
                                   'rank': r['ROAD_RANK'], 'len': r['LENGTH'], 'pts': sr.shape.points}
    nodes = {}
    for sr in shapefile.Reader(str(src / 'MOCT_NODE.shp'), encoding='cp949').iterShapeRecords():
        nid = sr.record['NODE_ID']
        if seoul(nid):
            nodes[nid] = {'name': sr.record['NODE_NAME'], 'pt': sr.shape.points[0]}
    DATA.mkdir(parents=True, exist_ok=True)
    pickle.dump(links, open(DATA / 'seoul_links.pkl', 'wb'))
    pickle.dump(nodes, open(DATA / 'seoul_nodes.pkl', 'wb'))
    print(f'서울 링크 {len(links)}개, 노드 {len(nodes)}개 → {DATA}')


if __name__ == '__main__':
    main(sys.argv[1])
