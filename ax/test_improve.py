"""개선 루프의 검증·게이트 동작 시험 (AI 개선안 대신 사람이 만든 개선안을 넣는다. 실제 사전·예시 파일은 건드리지 않음).
  A. 채택돼야 함: 시험용 통제(소공로 원문의 '한국은행앞'을 줄임말 '한은앞'으로 바꿈)에 지명 사전 '한은앞 = 한국은행앞교차로'
  B. 검증에서 거부돼야 함: 후보에 없는 노드를 고른 지명 사전
  C. 게이트에서 거부돼야 함: 1103082의 시작 지명을 '테헤란로115길'로 채우는 해석 예시 (정답은 시작 없음)
"""
import json
import tempfile
from pathlib import Path

import extract
import improve
import locate
from extract import Segment
from improve import AliasFix, Proposal, candidates, gate, gold_state, validate
from network import Network, acc_to_tm

tmp = Path(tempfile.mkdtemp())
for mod, name in ((extract, 'EXAMPLES_FILE'), (improve, 'EXAMPLES_FILE'), (locate, 'ALIASES_FILE'), (improve, 'ALIASES_FILE')):
    setattr(mod, name, tmp / ('examples.json' if 'EXAMPLES' in name else 'aliases.json'))

net = Network()
gold = {i['incident']['acc_id']: i['incident'] for i in json.load(open(improve.GOLD))['items']}


def run(title, case, p):
    cands = candidates(net, case['road'], acc_to_tm(case['incident']['grs80tm_x'], case['incident']['grs80tm_y']))
    ok, why, ex, al = validate(net, case, p, cands)
    line = f'{title}\n  검증: {"통과" if ok else "거부"} ({why})'
    if ok:
        passed, problems, gained = gate(gold_state(net, extract.load_examples(), locate.load_aliases()), gold_state(net, ex, al))
        line += f'\n  게이트: {"통과 → 채택" if passed else "거부"} {problems or gained}'
    print(line)


inc_a = {**gold['1085188'], 'acc_id': 'TEST-A', 'acc_info': gold['1085188']['acc_info'].replace('한국은행앞', '한은앞')}
case_a = {'kind': '지명 못 찾음', 'road': '소공로', 'place': '한은앞', 'detail': [], 'incident': inc_a}
node = next(c['node_id'] for c in candidates(net, '소공로', acc_to_tm(inc_a['grs80tm_x'], inc_a['grs80tm_y'])) if c['name'] == '한국은행앞교차로')
run('A. 줄임말 지명 사전 (채택돼야 함)', case_a,
    Proposal(kind='지명 사전', aliases=[AliasFix(road='소공로', place='한은앞', node=node)], segments=[], reason='한은 = 한국은행', confidence='높음'))
run('B. 후보에 없는 노드 (검증에서 거부돼야 함)', case_a,
    Proposal(kind='지명 사전', aliases=[AliasFix(road='소공로', place='한은앞', node='9999999999')], segments=[], reason='시험', confidence='낮음'))
case_c = {'kind': '지명 못 찾음', 'road': '테헤란로115길', 'place': '올림픽대로 진입램프', 'detail': [], 'incident': gold['1103082']}
run('C. 정답과 어긋나는 해석 예시 (검증 또는 게이트에서 거부돼야 함)', case_c,
    Proposal(kind='해석 예시', aliases=[], segments=[Segment(road='테헤란로115길', start='테헤란로115길', end='올림픽대로 진입램프', point=None,
                                                         direction='한방향', closure='전면', time_text='08:30~15:30')],
             reason='시험', confidence='낮음'))
print('실제 사전·예시 파일 변경 없음:', not (improve.ROOT / 'eval' / 'aliases.json').exists(), not (improve.ROOT / 'eval' / 'examples.json').exists())

# D. 게이트 단위 시험: 정답 상태를 직접 만들어 넣는다
before = ({('1', 0, 'road'), ('1', 0, 'start')}, {'1|소공로': '확정', '2|도림로': '추정'}, {'1|소공로': {'02699'}})
for title, after, expect in (
        ('맞던 필드가 틀려짐', ({('1', 0, 'road')}, before[1], before[2]), False),
        ('등급이 내려감', (before[0], {'1|소공로': '추정', '2|도림로': '추정'}, before[2]), False),
        ('영향 정류장이 사라짐', (before[0], before[1], {'1|소공로': set()}), False),
        ('좋아지기만 함', (before[0] | {('1', 0, 'end')}, {'1|소공로': '확정', '2|도림로': '확정'}, {'1|소공로': {'02699', '02144'}}), True)):
    passed, problems, gained = gate(before, after)
    print(f"D. {title}: 게이트 {'통과' if passed else '거부'} {'✓' if passed == expect else '✗ 예상과 다름'} {problems or gained}")
