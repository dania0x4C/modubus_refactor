# 모두버스 프로토타입 현황 (2026-10-05)

서울 시내버스 기준으로, 교통약자의 **버스 정보 확인·길찾기**와 **주변·동일 버스 탑승자에게 탑승 도움 요청**을 하는 아이폰용 웹앱(PWA) 프로토타입이다.

## 문서 안내
| 문서 | 내용 |
|---|---|
| [status.md](status.md) (이 문서) | 지금 무엇이 되어 있고, 어떻게 돌리고, 무엇이 남았는지 |
| [decision-log.md](decision-log.md) | 기능별 선택·차선책·API 장단점·버그 수정·테스트 결과 (1~5장) |
| [personas.md](personas.md) | 페르소나 4명과 빠진 기능 점검 |
| [data-sources.md](data-sources.md) | AX(크롤링+Claude)용 우회·통제 정보 출처와 이용조건 |
| [../README.md](../README.md) | 백엔드 실행·API 목록 |
| [../introduce.md](../introduce.md) | 기존 백엔드 리팩토링·호출 최적화 기록 |
| `../../ModubusWeb/README.md` | 웹앱 실행·화면별 기능 |

## 구성
```
modubus/
├── ModubusBackend/   NestJS + Prisma + MySQL (이 저장소)
│   ├── src/bus          버스 정보 (주변 정류장, 도착, 정류장 검색, 탑승 등록)
│   ├── src/route        길찾기 (목적지 검색, 버스↔버스 환승 경로)
│   ├── src/help-request 도움 요청 (지오펜싱·동일 버스, 만료, 메시지)
│   ├── src/user         기기 인증, 내 정보, 즐겨찾기
│   └── test/            웹앱 연동 계약 e2e
└── ModubusWeb/       React + Vite PWA (백엔드가 같은 출처에서 서빙, /api/*)
```

## 화면과 기능
| 화면 | 기능 |
|---|---|
| 홈 | 도움이 필요해요 / 도와줄게요 + 길찾기·버스 정보 / 내 정보·글자 크기 |
| 길찾기 | 목적지 검색 → 버스 경로(환승 포함) → 단계별 안내(타는 곳 실시간 도착·내리는 곳·환승 걷기) → 구간별 도움 요청. 목적지 전에는 내 주변 버스(정류장 찾기·즐겨찾기·저상버스만) |
| 도움 받기 | 도움 유형·인상착의 자동 채움 → 탈 버스 한 번 누르면 요청 → 내 버스 실시간 도착, N분 뒤 만료, 수락 알림, 빠른 메시지, 완료 |
| 도와주기 | 50m 이내 + 내가 탄 버스 요청을 한 목록으로 → 수락 → 이렇게 도와주세요, 빠른 메시지, 도움 완료 / 못 도와줄 것 같아요, 도운 횟수 |
| 내 정보 | 이용자 유형(추천 도움 자동 선택), 기본 도움 유형, 인상착의, 글자 크기 3단계, 음성 안내 |

접근성: 큰 글씨(20px 기본, 3단계 확대), 높은 대비(초록 #17603b on 흰색 ≈ 7.6:1), 48~60px 터치 영역, VoiceOver용 `aria-live` 알림, 선택형 음성 안내.
디자인: 구성은 모두버스 PPT, 톤은 gumato.kro.kr 오마주(흰 배경·숲색 초록·Pretendard·알약 메뉴·밑줄 탭).

## 실행
```bash
cd ModubusBackend
docker compose up -d modubus-database
DATABASE_URL=mysql://root:rootpw@127.0.0.1:3306/db npx prisma migrate deploy
cd ../ModubusWeb && npm install && npm run build          # 웹앱 빌드 → 백엔드가 서빙
cd ../ModubusBackend && npx nest build
DATABASE_URL=mysql://root:rootpw@127.0.0.1:3306/db node dist/src/main.js
# http://localhost:3000  (두 사용자 테스트: 일반 창 + 시크릿 창)
```
- 테스트 모드는 API별로 켠다: `BUS_API_MOCK`(서울 버스), `PLACE_API_MOCK`(카카오), `ROUTE_API_MOCK`(ODsay). 세 키 모두 실데이터 확인이 끝나 기본은 모두 끈다. ODsay는 일 30건이라 반복 테스트할 때만 `ROUTE_API_MOCK=true`.
- 버스가 테스트 데이터면 모든 창이 서울시청 위치를 쓴다. 실데이터에서 서울 밖이면 내 정보 → 위치 기준 → "서울시청(테스트)".
- `.env`의 `DATABASE_URL` 호스트 `modubus-database`는 도커 안에서만 맞다. PC에서 띄울 때는 `127.0.0.1`.

## 외부 API와 키 상태
| 용도 | API | `.env` | 상태 |
|---|---|---|---|
| 정류장·도착·정류장 검색 | 서울 버스 `ws.bus.go.kr` | `BUS_API_KEY` | ✅ 실데이터 확인 (2026-10-05) |
| 목적지 검색 | 카카오 로컬 키워드 | `KAKAO_REST_API_KEY` | ✅ 실데이터 확인 |
| 버스 경로 | ODsay `searchPubTransPathT`(버스만) | `ODSAY_KEY` | ✅ 새 키로 실데이터 확인 (Basic, 일 30건 한도 → 자동 테스트는 `ROUTE_API_MOCK`) |
| 우회·통제(AX) | 서울 열린데이터광장 돌발정보 (`AccInfo`) | `SEOUL_OPEN_API_KEY` | ✅ 실데이터 확인 (2026-10-05 기준 진행 중 33건: 공사 A04 20, 행사 A10 8, A11 3, 사고 A01 2) — AX 단계에서 사용 |

외부 호출은 모두 TTL 캐시 + in-flight 공유 + 헤더 검증 + `/metrics` 계측을 따른다(introduce.md 7장 방식). 실제 키로는 아직 검증하지 못했다.

### 키 발급 링크
공공데이터포털은 계정 하나의 인증키로 여러 서비스를 쓰지만, **서비스마다 "활용신청"을 따로** 해야 한다. 개발계정은 서비스별 일 1,000건 수준이고, 운영계정은 활용 사례를 내고 늘린다.

| 필요한 것 | 신청 링크 | 우리가 쓰는 기능 | `.env` |
|---|---|---|---|
| 서울 정류소정보조회 | https://www.data.go.kr/data/15000303/openapi.do | 주변 정류장, 정류장 도착 정보, 정류장 검색 | `BUS_API_KEY` |
| 서울 버스도착정보조회 | https://www.data.go.kr/data/15000314/openapi.do | 노선별 도착 정보(기존 코드) | `BUS_API_KEY` |
| 서울 노선정보조회 | https://www.data.go.kr/data/15000193/openapi.do | 노선 ID·노선 정류장(기존 기사 모듈, 버스 번호 찾기 예정) | `BUS_API_KEY` |
| 서울 버스위치정보조회 | https://www.data.go.kr/data/15000332/openapi.do | 노선 차량 위치(기존 기사 모듈) | `BUS_API_KEY` |
| 카카오 로컬(장소 검색) | https://developers.kakao.com/console/app → 앱 만들기 → REST API 키 (문서: https://developers.kakao.com/docs/latest/ko/local/dev-guide) | 길찾기 목적지 검색 | `KAKAO_REST_API_KEY` |
| ODsay 대중교통 경로 | https://lab.odsay.com/ → 회원가입 → 애플리케이션 등록 → API 키 (서버 IP 등록 칸 확인) | 길찾기 버스 경로 | `ODSAY_KEY` |
| 서울 실시간 돌발 정보 (AX) | https://data.seoul.go.kr/dataList/OA-13315/A/1/datasetView.do → 로그인 → 인증키 신청 | 우회·통제 정보 | (AX 단계에서 추가) |

키는 채팅·커밋에 올리지 말고 `.env`에 직접 넣는다(`.env`는 `.gitignore` 대상).

## 테스트
| 종류 | 위치 | 결과 |
|---|---|---|
| 웹앱 연동 계약 e2e | `test/web-app-contract.e2e-spec.ts` (`npm run test:e2e`, DB `db_test`) | 37건 통과 |
| 길찾기 응답 해석·외부 호출 최적화 | `src/route/route.service.spec.ts`, `src/api/bus-stop-api/bus-stop-api.optimization.spec.ts` | 9건 통과 |
| 브라우저 시나리오 (휠체어 이용자 + 대학생 도우미, 14단계) | 헤드리스 Chrome, 별도 3001번 서버 | 통과, 콘솔 에러·5xx 없음 |
| 레이아웃 이동량 | 홈·길찾기·도와주기 진입 및 대기 | 0 |
| **실데이터 시나리오** (서울 버스·카카오 실제 키) | 실제 시청역 도착 정보, 정류장·목적지 검색, 실제 버스로 동일 버스 매칭 → 수락 → 완료 | 통과, 외부 호출 4회 |

자동 테스트는 사용 중인 3000번 서버를 건드리지 않도록 `PORT=3001` + `db_test`에서 돈다.
Nest가 자동 생성한 기존 빈 단위 테스트 7개는 의존성 주입 미설정으로 실패한다(이번 작업 이전부터의 문제).

## 남은 일
1. ~~키 발급~~ 서울 버스·카카오·ODsay 모두 실데이터 확인 완료. 배포 시 ODsay에 배포 서버 IP 등록 필요
2. **서울경찰청 집회·통제정보 사용 허락** (교통정보센터 전산실 02-700-5246, 서면으로) — 허락 전에는 수집·서비스 사용 안 함
3. **AX 단계**: 돌발정보 API + 정보소통광장 목록 수집 → Claude로 비정형 텍스트 구조화 → 노선·정류장 매칭 → 앱 경고. 측정은 우회 기간 단위(노선×정류장×시간), 시간 기준 분할 평가로 규칙 기반과 비교
4. **실사용 측정**: 요청→수락 시간, 매칭(완료) 성공률, 만료율 — `acceptedAt`·`finishedAt`·상태(COMPLETED/CANCELLED/EXPIRED)로 집계 가능
5. 버스 번호로 노선 찾기, 하차 정류장 알림, 백그라운드 웹 푸시(HTTPS 배포 후), 기사 앱 연동
6. 아이폰 실기기 확인 (HTTPS 필요: 배포 또는 터널)
