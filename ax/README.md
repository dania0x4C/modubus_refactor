# ax — 통제 정보 분석 배치 (Python)

서울시 통제 원문을 정리(AI)하고, 위치·영향 정류장을 찾고(코드), 자동 검증해 등급을 매긴다.
서비스 서버(NestJS)는 이 결과만 읽는다. 설계와 수치는 [docs/ax-design.md](../docs/ax-design.md), [docs/ax-metrics.md](../docs/ax-metrics.md).

## 준비 (처음 한 번)
```bash
cd ax
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# 국가교통정보센터 표준 노드링크(shp) 압축을 풀고, 서울만 뽑아 data/에 저장
.venv/bin/python build_network.py <MOCT_LINK.shp가 있는 폴더>
```
키는 백엔드 `.env`에서 읽는다: `SEOUL_OPEN_API_KEY`, `BUS_API_KEY`, `KAKAO_REST_API_KEY`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `AI_DAILY_REQUEST_LIMIT`.

## 실행
```bash
.venv/bin/python analyze.py              # 지금 진행 중인 통제 → 1단계(위치 검증)까지. 돌발정보 API 1회
.venv/bin/python analyze.py --observe    # 진행 중인 전면통제는 2단계(버스 위치로 실제 운행 확인)까지
.venv/bin/python evaluate.py [--stops]   # 정답 데이터로 수치 측정. 직전 실행과 무엇이 달라졌는지 출력
.venv/bin/python region_eval.py          # 시청·광화문 구역 노선 전체 정류장 매칭 평가
.venv/bin/python improve.py [--from-eval] [--max 5]   # 개선 루프: 검수 목록 → AI 개선안 → 검증 → 평가 게이트 → 허용 범위 → 채택
.venv/bin/python improve.py --list | --approve <키> | --revalidate   # 승인 대기 목록 / 사람 승인 / 채택 규칙 재검증
.venv/bin/python holdout_check.py out/report-*.json   # 처음 보는 통제의 원문 해석을 다른 모델 정리와 비교
.venv/bin/python test_improve.py         # 개선 루프의 채택·거부 경로 시험 (실제 사전·예시 파일은 안 건드림)
```
결과는 `out/report-*.json`, 평가 수치는 `eval/results.json`, `eval/region_results.json`.

## 파일
| 파일 | 역할 |
|---|---|
| `extract.py` | 원문 → 구간 목록 (Claude 구조화 출력) + 비교용 규칙 파서 |
| `locate.py` | 1단계: 끝 지명 → 도로망 노드(노드 이름 → 카카오), 구간 연결, 자동 검사, 등급 |
| `stops.py` | 통제 링크 → 영향 정류장·노선 |
| `observe.py` | 2단계: 통제 중 버스 위치로 노선별 통과/우회/판정 보류 |
| `route_check.py` | 3단계: 길찾기 후보 × 영향 정류장 (서버가 사용자 요청 때 하는 조회) |
| `stop_match.py` | 정류장 → 도로 링크 HMM 매칭과 공식 거리 검증 (평가용) |
| `improve.py` | 개선 루프. 지명 사전(`eval/aliases.json`)·해석 예시(`eval/examples.json`)를 게이트 통과 시에만 추가, 기록은 `eval/improve_log.json` |
| `label_check.py` | 평가 정답을 다른 모델이 독립 작성해 비교 |
| `region_method_check.py`, `compare_stop_methods.py` | 영향 정류장 판정 방법(단순 규칙 vs HMM) 비교 |
| `apis.py` | 공식 API 호출 (캐시, 1초 간격, 오류면 중단, 호출 수 기록) |

## 규칙이 못 풀면 Claude, 통과하면 규칙으로
`analyze.py`는 규칙(지명 사전 → 노드 이름 → 카카오, 도로 이름 별칭)으로 못 푼 건만 그 자리에서 Claude에게 넘긴다(`--no-improve`로 끔, `--improve-max`로 건수 제한).
자동 반영은 지명 사전·도로 이름 별칭만. 해석 예시, 확신 낮음, 하루 5건 초과는 승인 대기. 판정 기준과 코드는 AI가 바꾸지 않는다.

## 지키는 것
- AI는 원문 정리만 한다. 좌표·경로·판정은 코드와 공식 데이터로 한다.
- 규칙을 바꾸면 `evaluate.py`를 다시 돌려 **전체에서 새로 맞은 것과 새로 틀린 것을 둘 다** 확인한다.
- 같은 API 요청은 캐시해서 다시 보내지 않는다. 오류 응답이면 즉시 멈춘다.
