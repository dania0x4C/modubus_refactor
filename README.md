# 모두버스 Backend

<p align="center"><img src="docs/images/preview.png" width="360" alt="모두버스 서비스 화면"></p>

모두버스 어플리케이션 백엔드 repository 입니다.

### how to run the server

1. 프로젝트 루트 디렉토리에서 `chmod +x ./scripts/*.sh` 명령어를 통해 스크립트 실행 권한을 부여합니다.
2. `./scripts/start.sh` 명령어로 스크립트를 실행합니다. 도커 컨테이너의 쉘로 진입됩니다.
3. 도커 컨테이너 내부의 쉘에서 `./scripts/run-server.sh` 스크립트를 실행합니다. 어플리케이션 실행을 위한 세팅 후 서버가 실행됩니다.
   3-1. 백그라운드에서 서버를 실행하려면 `./scripts/background-run-server.sh` 스크립트를 실행합니다. `server.log` 파일에 서버 로그가 저장됩니다.
4. `.env` 파일에 아래 환경변수를 설정해야 합니다.
   - `DATABASE_URL` (MySQL 접속 정보)
   - `JWT_SECRET`
   - `BUS_API_KEY` (서울/TAGO 버스 공공 API)
   - `KAKAO_REST_API_KEY`
   - `ODSAY_KEY`
5. DB 스키마를 최신 상태로 맞추려면 `npx prisma migrate deploy`를 실행합니다.

### 주요 기능

- **버스 예약/취소**: `/bus/station` — 승객이 노선·정류장을 예약, 취소
- **BLE 탑승확인**: `/bus/board-confirm` — 정류장 근처에서 BLE로 예약한 버스의 비콘을 감지했을 때 물리적 탑승을 확정 (예약과는 별개 상태)
- **내 예약 상태 조회**: `/bus/my-boarding`
- **기사용 실시간 정보(롱폴링)**: `/driver/bus-info` — 버스 위치·탑승자 정보가 바뀌거나 25초 타임아웃될 때까지 대기 후 응답
- **주변 도움 요청(지오펜싱)**: `/help-request/*` — "이 버스 탈 건데 도와주세요"를 반경 50m 내 다른 이용자에게 브로드캐스트, 롱폴링으로 수신/수락

- **웹앱용 버스 정보**: `/bus/nearby-stations`, `/bus/arrivals` — 서울 버스 API 기반 주변 정류장·도착 정보(차량번호·저상 여부)
- **웹앱용 탑승 등록**: `/bus/ride` — 도착 정보에서 고른 실제 차량에 탑승 중임을 등록 (동일 버스 도움 요청 매칭용)
- **길찾기(버스↔버스 환승)**: `/route/places`(목적지 검색, 카카오), `/route/plans`(경로, ODsay 버스만) — 구간별 탈 정류장 번호 포함
- **정류장 검색·즐겨찾기·내 정보**: `/bus/stations`, `/user/favorite`, `/user/me`
- **도움 요청 진행**: 도움 유형·인상착의, 10분 만료, 완료/취소/만료 구분, 빠른 메시지, 도운 횟수 (`/help-request/*`)
- **동일 버스 도움 요청**: `/help-request/same-bus` — 내가 탄 차량(차량 미지정 요청은 같은 노선)의 요청을 롱폴링으로 수신

`BUS_API_MOCK=true`로 실행하면 서울 버스 API 대신 테스트 데이터로 동작합니다(키가 없을 때 개발용). 웹앱(`../ModubusWeb`)을 빌드해 두면 같은 서버에서 서빙되고, 웹앱은 `/api/*` 경로로 호출합니다.

### 테스트

```bash
docker compose up -d modubus-database
docker exec modubus-database mysql -uroot -prootpw -e "CREATE DATABASE IF NOT EXISTS db_test"
DATABASE_URL=mysql://root:rootpw@127.0.0.1:3306/db_test npx prisma migrate deploy
npm run test:e2e   # 웹앱 ↔ 백엔드 연동 계약 테스트 (test/web-app-contract.e2e-spec.ts, db_test 사용)
npx jest src/route src/api/bus-stop-api/bus-stop-api.optimization.spec.ts   # 길찾기 해석·외부 호출 최적화
```

인증은 별도 로그인 없이 기기 fingerprint 기반 JWT(`/user/check-device`)를 사용하며, `/bus`, `/user`, `/help-request` 하위 API는 모두 이 토큰이 필요합니다.

> **주의**: 과거 커밋에 하드코딩되어 있던 공공 API 키가 있어 git 히스토리에 노출되어 있습니다. 재발급을 권장합니다.

# 서비스 문서
https://www.notion.so/7e633c82b7a244c0a5fed6227e397b74?v=186628b210ef806eba43000c280ee292
