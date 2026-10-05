// e2e 테스트 환경: 로컬 Docker MySQL(modubus-database)에 붙고, 서울 버스 API는 테스트 데이터로 동작시킨다.
// Prisma는 이미 설정된 환경변수를 .env로 덮어쓰지 않으므로 여기서 먼저 지정한다.
process.env.DATABASE_URL =
  process.env.E2E_DATABASE_URL ?? 'mysql://root:rootpw@127.0.0.1:3306/db_test'
process.env.BUS_API_MOCK = 'true'
process.env.ROUTE_API_MOCK = 'true'
process.env.PLACE_API_MOCK = 'true'
// JWT_SECRET 등 나머지 값은 .env에서 읽는다
// eslint-disable-next-line @typescript-eslint/no-var-requires
require('dotenv').config()
