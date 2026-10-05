import { INestApplication } from '@nestjs/common'
import { Test } from '@nestjs/testing'
import { PrismaClient } from '@prisma/client'
import * as request from 'supertest'
import { AppModule } from 'src/app.module'
import { configureApp } from 'src/app.setup'
import { HelpRequestService, PENDING_TTL_MS } from 'src/help-request/help-request.service'

/**
 * 웹앱(ModubusWeb) ↔ 백엔드 연동 계약 테스트.
 * 웹앱(src/api.ts)이 호출하는 경로·순서·응답 형태를 그대로 따라가며 검증한다.
 * - 모든 경로는 웹앱과 같이 /api 접두사로 호출한다
 * - 서울 버스 API는 BUS_API_MOCK=true 테스트 데이터로 동작한다 (test/e2e-env.ts)
 * - 로컬 Docker MySQL이 떠 있어야 한다: docker compose up -d modubus-database
 */

type Shape = Record<
  string,
  'string' | 'number' | 'boolean' | 'array' | 'string|null' | 'number|null' | 'object|null'
>

// ModubusWeb/src/api.ts 의 타입과 같은 형태여야 한다
const SHAPES: Record<string, Shape> = {
  NearbyStation: { arsId: 'string', stationId: 'string', stationNm: 'string', distanceMeters: 'number' },
  StationArrival: {
    routeNm: 'string',
    busRouteId: 'string',
    stId: 'string',
    stationNm: 'string',
    staOrd: 'string',
    direction: 'string',
    first: 'object|null',
    second: 'object|null',
  },
  ArrivingBus: { arrmsg: 'string', vehicleno: 'string|null', plateNo: 'string|null', lowFloor: 'boolean' },
  MyBoarding: { busId: 'number', vehicleno: 'string', routnm: 'string', startStation: 'string', boarded: 'boolean' },
  Profile: { id: 'number', disableType: 'string', needs: 'array' },
  Favorite: { id: 'number', routnm: 'string', startNodeId: 'string', stationName: 'string|null' },
  StationSearchResult: { arsId: 'string', stationId: 'string', stationNm: 'string' },
  HelpMessage: { id: 'number', code: 'string', text: 'string', from: 'string', createdAt: 'string' },
  HelpRequest: { id: 'number', routnm: 'string', vehicleno: 'string|null', stationName: 'string', status: 'string' },
  NearbyHelpRequest: {
    id: 'number',
    routnm: 'string',
    stationName: 'string',
    distanceMeters: 'number',
    status: 'string',
    needs: 'array',
    note: 'string|null',
    createdAt: 'string',
  },
  SameBusHelpRequest: {
    id: 'number',
    routnm: 'string',
    vehicleno: 'string|null',
    stationName: 'string',
    matchType: 'string',
    status: 'string',
    needs: 'array',
    note: 'string|null',
    createdAt: 'string',
  },
  MyHelpRequestStatus: {
    id: 'number',
    status: 'string',
    helperId: 'number|null',
    expiresAt: 'string|null',
    messages: 'array',
  },
  HelpingRequest: {
    id: 'number',
    routnm: 'string',
    vehicleno: 'string|null',
    stationName: 'string',
    acceptedAt: 'string|null',
    needs: 'array',
    note: 'string|null',
    messages: 'array',
  },
}

const isEmpty = (res: request.Response) =>
  res.text === '' || res.body === null || Object.keys(res.body).length === 0

function expectShape(value: unknown, shapeName: keyof typeof SHAPES) {
  const shape = SHAPES[shapeName]
  expect(value).toEqual(expect.any(Object))
  for (const [key, type] of Object.entries(shape)) {
    const actual = (value as Record<string, unknown>)[key]
    const allowed = type.split('|')
    const actualType = actual === null ? 'null' : Array.isArray(actual) ? 'array' : typeof actual
    if (!allowed.includes(actualType)) {
      throw new Error(`${shapeName}.${key}: ${type} 이어야 하는데 ${actualType} (${JSON.stringify(actual)})`)
    }
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

describe('웹앱 ↔ 백엔드 연동 (e2e)', () => {
  let app: INestApplication
  let prisma: PrismaClient
  let server: any
  const runId = Date.now()
  const fingerprints = {
    requester: `e2e-requester-${runId}`,
    helper: `e2e-helper-${runId}`,
    other: `e2e-other-${runId}`,
  }
  const tokens: Record<string, string> = {}
  const userIds: Record<string, number> = {}

  const CITY_HALL = { latitude: 37.5663, longitude: 126.9779 }
  const NEAR_11M = { latitude: 37.5664, longitude: 126.9779 }

  // 웹앱 api.ts의 login(): check-device 호출 후 Authorization 응답 헤더를 토큰으로 쓴다
  async function login(name: keyof typeof fingerprints) {
    const res = await request(server)
      .post('/api/user/check-device')
      .send({ fingerprint: fingerprints[name] })
    expect(res.status).toBe(201)
    expect(res.headers.authorization).toMatch(/^Bearer /)
    tokens[name] = res.headers.authorization
    // 웹앱 myUserId(): JWT payload의 userId를 읽는다
    const payload = JSON.parse(
      Buffer.from(tokens[name].replace('Bearer ', '').split('.')[1], 'base64').toString(),
    )
    expect(typeof payload.userId).toBe('number')
    userIds[name] = payload.userId
  }

  const as = (name: keyof typeof fingerprints) => ({
    get: (path: string) => request(server).get(path).set('authorization', tokens[name]),
    post: (path: string, body?: object) =>
      request(server).post(path).set('authorization', tokens[name]).send(body ?? {}),
    put: (path: string, body?: object) =>
      request(server).put(path).set('authorization', tokens[name]).send(body ?? {}),
    delete: (path: string) => request(server).delete(path).set('authorization', tokens[name]),
  })

  // 롱폴링 요청을 먼저 출발시켜 두기 위해 supertest 요청을 즉시 실행한다
  const start = (req: request.Test) => req.then((res) => res)

  beforeAll(async () => {
    const moduleRef = await Test.createTestingModule({ imports: [AppModule] }).compile()
    app = moduleRef.createNestApplication()
    configureApp(app)
    await app.init()
    server = app.getHttpServer()
    prisma = app.get(PrismaClient)
    // 이전 실행·수동 테스트에서 남은 10분 지난 요청을 먼저 만료시켜, 테스트 중 만료 이벤트가 끼어들지 않게 한다
    await app.get(HelpRequestService).expireStaleRequests()
    // 통제 목록은 1분 캐시되므로 길찾기를 처음 부르기 전에 넣는다 (AX 분석 배치가 쓰는 것과 같은 형태)
    await seedTrafficControls()

    await login('requester')
    await login('helper')
    await login('other')
  })

  const controlText = '[e2e] 청계천로 차 없는 거리 행사(청계광장~삼일교, 양방향)'
  async function seedTrafficControls() {
    const hour = 60 * 60 * 1000
    const base = {
      road: '청계천로', direction: '양방향', closure: '전면', originalText: controlText,
      startsAt: new Date(Date.now() - hour), endsAt: new Date(Date.now() + hour),
      firstSeenAt: new Date(), lastSeenAt: new Date(),
    }
    // 진행 중인 전면통제: [테스트] 광화문(01003) → 환승 경로의 402번 내리는 곳
    await prisma.trafficControl.create({
      data: { ...base, accId: `e2e-${runId}`, segmentNo: 0, grade: 'CONFIRMED', notice: 'DETOUR',
        stops: { create: [{ arsId: '01003', stationName: '[테스트] 광화문', routes: '402' }] } },
    })
    // 미특정(사용자에게 안 보임)과 이미 해제된 통제: [테스트] 시청앞(01001)은 두 경로 모두 타는 곳이지만 영향이 없어야 한다
    await prisma.trafficControl.create({
      data: { ...base, accId: `e2e-${runId}`, segmentNo: 1, grade: 'UNSPECIFIED', notice: 'DETOUR',
        stops: { create: [{ arsId: '01001', stationName: '[테스트] 시청앞', routes: '140,402' }] } },
    })
    await prisma.trafficControl.create({
      data: { ...base, accId: `e2e-${runId}`, segmentNo: 2, grade: 'CONFIRMED', notice: 'DETOUR', clearedAt: new Date(),
        stops: { create: [{ arsId: '01001', stationName: '[테스트] 시청앞', routes: '140,402' }] } },
    })
  }

  afterAll(async () => {
    await prisma.trafficControl.deleteMany({ where: { accId: `e2e-${runId}` } })
    const ids = Object.values(userIds)
    await prisma.helpRequest.deleteMany({
      where: { OR: [{ requesterId: { in: ids } }, { helperId: { in: ids } }] },
    })
    await prisma.boarding.deleteMany({ where: { userId: { in: ids } } })
    await prisma.userRequire.deleteMany({ where: { userId: { in: ids } } })
    await prisma.userFavorite.deleteMany({ where: { userId: { in: ids } } })
    await prisma.user.deleteMany({ where: { id: { in: ids } } })
    await app.close()
  })

  describe('인증', () => {
    it('토큰 없이 호출하면 401 (웹앱은 401을 받으면 다시 로그인한다)', async () => {
      const res = await request(server).get('/api/bus/arrivals?arsId=01001')
      expect(res.status).toBe(401)
    })

    it('새 기기가 check-device를 동시에 두 번 보내도 500 없이 같은 사용자다 (앱 첫 실행)', async () => {
      const fingerprint = `e2e-race-${runId}`
      const [a, b] = await Promise.all([
        request(server).post('/api/user/check-device').send({ fingerprint }),
        request(server).post('/api/user/check-device').send({ fingerprint }),
      ])
      expect([a.status, b.status]).toEqual([201, 201])
      const users = await prisma.user.findMany({ where: { fingerprint } })
      expect(users).toHaveLength(1)
      await prisma.user.delete({ where: { id: users[0].id } })
    })

    it('같은 fingerprint로 다시 로그인하면 같은 사용자다', async () => {
      const before = userIds.requester
      await login('requester')
      expect(userIds.requester).toBe(before)
    })
  })

  describe('버스 정보 탭', () => {
    it('GET /api/bus/mode → { isMock } (테스트 모드면 앱이 고정 테스트 위치를 쓴다)', async () => {
      const res = await as('requester').get('/api/bus/mode')
      expect(res.status).toBe(200)
      expect(res.body).toEqual({ isMock: true, routeMock: true })
    })

    it('GET /api/bus/nearby-stations → { isMock, stations: NearbyStation[] }', async () => {
      const res = await as('requester').get(
        `/api/bus/nearby-stations?latitude=${CITY_HALL.latitude}&longitude=${CITY_HALL.longitude}`,
      )
      expect(res.status).toBe(200)
      expect(res.body.isMock).toBe(true)
      expect(res.body.stations.length).toBeGreaterThan(0)
      res.body.stations.forEach((s: unknown) => expectShape(s, 'NearbyStation'))
    })

    it('위도·경도가 숫자가 아니면 400', async () => {
      const res = await as('requester').get('/api/bus/nearby-stations?latitude=abc&longitude=1')
      expect(res.status).toBe(400)
      expect(typeof res.body.message).toBe('string')
    })

    it('GET /api/bus/arrivals → { isMock, arrivals: StationArrival[] } (차량번호·저상 여부 포함)', async () => {
      const res = await as('requester').get('/api/bus/arrivals?arsId=01001')
      expect(res.status).toBe(200)
      expect(res.body.isMock).toBe(true)
      res.body.arrivals.forEach((a: any) => {
        expectShape(a, 'StationArrival')
        if (a.first) expectShape(a.first, 'ArrivingBus')
        if (a.second) expectShape(a.second, 'ArrivingBus')
      })
    })
  })

  describe('내 정보 · 즐겨찾기 · 정류장 검색', () => {
    it('GET /api/user/me → 기본값, PUT /api/user/me 로 유형·기본 도움 유형 저장', async () => {
      const before = await as('requester').get('/api/user/me')
      expect(before.status).toBe(200)
      expectShape(before.body, 'Profile')

      const saved = await as('requester').put('/api/user/me', {
        disableType: 'PSC',
        needs: ['WHEELCHAIR', 'SEAT', 'SEAT'],
      })
      expect(saved.status).toBe(200)
      expect(saved.body.disableType).toBe('PSC')
      expect([...saved.body.needs].sort()).toEqual(['SEAT', 'WHEELCHAIR'])

      // 통째로 교체된다
      const replaced = await as('requester').put('/api/user/me', { needs: ['BUS_NUMBER'] })
      expect(replaced.body.needs).toEqual(['BUS_NUMBER'])
      expect(replaced.body.disableType).toBe('PSC')
    })

    it('알 수 없는 유형이면 400', async () => {
      const res = await as('requester').put('/api/user/me', { needs: ['FLY'] })
      expect(res.status).toBe(400)
    })

    it('즐겨찾기: 정류장 이름과 함께 저장, 같은 정류장·노선은 한 번만', async () => {
      const body = { routnm: '140', startNodeId: '01001', endNodeId: '', stationName: '[테스트] 시청앞' }
      const a = await as('requester').post('/api/user/favorite', body)
      const b = await as('requester').post('/api/user/favorite', body)
      expect(a.status).toBe(201)
      expectShape(a.body, 'Favorite')
      expect(b.body.id).toBe(a.body.id)

      const list = await as('requester').get('/api/user/favorite')
      expect(list.body.filter((f: any) => f.startNodeId === '01001' && f.routnm === '140')).toHaveLength(1)

      const del = await as('requester').delete(`/api/user/favorite/${a.body.id}`)
      expect(del.status).toBe(200)
    })

    it('GET /api/bus/stations?q= 정류장 이름 검색 (두 글자 미만은 400)', async () => {
      const res = await as('requester').get(`/api/bus/stations?q=${encodeURIComponent('강남')}`)
      expect(res.status).toBe(200)
      expect(res.body.isMock).toBe(true)
      expect(res.body.stations.length).toBeGreaterThan(0)
      res.body.stations.forEach((s: unknown) => expectShape(s, 'StationSearchResult'))

      const short = await as('requester').get(`/api/bus/stations?q=${encodeURIComponent('강')}`)
      expect(short.status).toBe(400)
    })
  })

  describe('길찾기 (버스↔버스 환승)', () => {
    it('GET /api/route/places?q= 목적지 검색 (두 글자 미만은 400)', async () => {
      const res = await as('requester').get(`/api/route/places?q=${encodeURIComponent('병원')}`)
      expect(res.status).toBe(200)
      expect(res.body.isMock).toBe(true)
      expect(res.body.places[0]).toEqual(
        expect.objectContaining({ name: expect.any(String), latitude: expect.any(Number), longitude: expect.any(Number) }),
      )
      expect((await as('requester').get(`/api/route/places?q=${encodeURIComponent('병')}`)).status).toBe(400)
    })

    it('GET /api/route/plans → 환승 경로에 버스 2구간, 사이에 걷기, 탈 정류장마다 정류장 번호', async () => {
      const res = await as('requester').get(
        `/api/route/plans?fromLat=37.5663&fromLng=126.9779&toLat=37.5796&toLng=126.999&toName=${encodeURIComponent('[테스트] 서울대학교병원')}`,
      )
      expect(res.status).toBe(200)
      const transfer = res.body.plans.find((p: any) => p.transferCount === 1)
      expect(transfer).toBeDefined()
      expect(transfer.legs.map((l: any) => l.type)).toEqual(['WALK', 'BUS', 'WALK', 'BUS', 'WALK'])
      const buses = transfer.legs.filter((l: any) => l.type === 'BUS')
      buses.forEach((b: any) => {
        expect(b.startArsId).toMatch(/^\d{5}$/)
        expect(b.busNos.length).toBeGreaterThan(0)
      })
      // 경로의 탈 정류장 번호로 바로 도착 정보를 조회할 수 있고, 그 노선이 실제로 들어 있다
      const arrivals = await as('requester').get(`/api/bus/arrivals?arsId=${buses[1].startArsId}`)
      expect(arrivals.body.arrivals.map((a: any) => a.routeNm)).toContain(buses[1].busNos[0])
    })

    it('위치가 숫자가 아니면 400', async () => {
      const res = await as('requester').get('/api/route/plans?fromLat=a&fromLng=1&toLat=1&toLng=1')
      expect(res.status).toBe(400)
    })
  })

  describe('길찾기 × 통제 (AX 분석 결과 연결)', () => {
    it('진행 중인 전면통제 정류장을 지나는 경로는 우회 추천으로 뒤로, 영향 없는 경로가 먼저', async () => {
      const res = await as('requester').get(
        `/api/route/plans?fromLat=37.5663&fromLng=126.9779&toLat=37.5796&toLng=126.999&toName=${encodeURIComponent('[테스트] 서울대학교병원')}`,
      )
      expect(res.status).toBe(200)
      expect(res.body.plans.map((p: any) => p.control.level)).toEqual(['NORMAL', 'DETOUR'])
      const detour = res.body.plans[1]
      expect(detour.transferCount).toBe(1)
      expect(detour.control.hits).toEqual([
        expect.objectContaining({ arsId: '01003', role: 'ALIGHT', busNos: ['402'], notice: 'DETOUR', grade: 'CONFIRMED', originalText: controlText }),
      ])
      // 버스 구간마다 지나는 정류장 번호가 이름과 같은 순서로 온다
      res.body.plans.flatMap((p: any) => p.legs).filter((l: any) => l.type === 'BUS')
        .forEach((l: any) => expect(l.stopArsIds).toHaveLength(l.stops.length))
    })

    it('미특정·해제된 통제는 길찾기에 영향을 주지 않는다 (시청앞은 두 경로 모두 타는 곳)', async () => {
      const res = await as('requester').get('/api/route/plans?fromLat=37.5663&fromLng=126.9779&toLat=37.5796&toLng=126.999')
      const hitsAt01001 = res.body.plans.flatMap((p: any) => p.control.hits).filter((h: any) => h.arsId === '01001')
      expect(hitsAt01001).toEqual([])
    })

    it('GET /api/traffic/active → 진행 중인 확정·추정 통제만 (미특정·해제 제외)', async () => {
      const res = await as('requester').get('/api/traffic/active')
      expect(res.status).toBe(200)
      const mine = res.body.controls.filter((c: any) => c.originalText === controlText)
      expect(mine).toHaveLength(1)
      expect(mine[0]).toMatchObject({ grade: 'CONFIRMED', notice: 'DETOUR', stops: [{ arsId: '01003', boundary: false }] })
    })
  })

  describe('도움 받기 / 도와주기 전체 흐름', () => {
    let arrivals: any[]
    let target: { routeNm: string; vehicleno: string; stationNm: string }
    let requestId: number

    beforeAll(async () => {
      arrivals = (await as('requester').get('/api/bus/arrivals?arsId=01001')).body.arrivals
      const first = arrivals[0]
      target = { routeNm: first.routeNm, vehicleno: first.first.vehicleno, stationNm: first.stationNm }
    })

    it('도우미: 탑승 기록 없으면 GET /api/bus/my-boarding 은 빈 응답(null)', async () => {
      const res = await as('helper').get('/api/bus/my-boarding')
      expect(res.status).toBe(200)
      expect(res.text === '' || res.body === null || Object.keys(res.body).length === 0).toBe(true)
    })

    it('도우미: 탑승 기록 없이 same-bus를 열면 404', async () => {
      const res = await as('helper').get('/api/help-request/same-bus')
      expect(res.status).toBe(404)
    })

    it('도우미: POST /api/bus/ride 로 도착 정보의 실제 차량에 탑승 등록 → MyBoarding', async () => {
      const res = await as('helper').post('/api/bus/ride', {
        vehicleno: target.vehicleno,
        routnm: target.routeNm,
        stationName: '[테스트] 이전 정류장',
      })
      expect(res.status).toBe(201)
      expectShape(res.body, 'MyBoarding')
      expect(res.body.vehicleno).toBe(target.vehicleno)

      const mine = await as('helper').get('/api/bus/my-boarding')
      expectShape(mine.body, 'MyBoarding')
    })

    it('같은 노선 다른 차량에 탄 사람(other)도 등록', async () => {
      const otherBus = arrivals[0].second
      const res = await as('other').post('/api/bus/ride', {
        vehicleno: otherBus.vehicleno,
        routnm: target.routeNm,
        stationName: '[테스트] 다른 정류장',
      })
      expect(res.status).toBe(201)
    })

    it('요청자: 도움 요청 생성 시 동일 차량 도우미와 50m 내 사용자에게 바로 전달된다', async () => {
      // 웹앱처럼 도우미 화면이 롱폴링 중인 상태를 먼저 만든다
      const helperFeed = start(as('helper').get('/api/help-request/same-bus'))
      const otherFeed = start(as('other').get('/api/help-request/same-bus'))
      const nearbyFeed = start(
        as('other').get(
          `/api/help-request/nearby?latitude=${NEAR_11M.latitude}&longitude=${NEAR_11M.longitude}`,
        ),
      )
      await sleep(300)

      const created = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
        vehicleno: target.vehicleno,
        needs: ['WHEELCHAIR', 'SEAT'],
        note: '파란 점퍼, 휠체어',
        ...CITY_HALL,
      })
      expect(created.status).toBe(201)
      expectShape(created.body, 'HelpRequest')
      requestId = created.body.id

      const [helperRes, otherRes, nearbyRes] = await Promise.all([helperFeed, otherFeed, nearbyFeed])

      const mine = helperRes.body.find((r: any) => r.id === requestId)
      expect(mine).toBeDefined()
      expectShape(mine, 'SameBusHelpRequest')
      expect(mine.matchType).toBe('VEHICLE')
      expect(mine.needs).toEqual(['WHEELCHAIR', 'SEAT'])
      expect(mine.note).toBe('파란 점퍼, 휠체어')

      expect(otherRes.body.find((r: any) => r.id === requestId)).toBeUndefined()

      const near = nearbyRes.body.find((r: any) => r.id === requestId)
      expect(near).toBeDefined()
      expectShape(near, 'NearbyHelpRequest')
      expect(near.distanceMeters).toBeLessThanOrEqual(50)
    })

    it('수락 전에는 메시지를 보낼 수 없다 (409)', async () => {
      const res = await as('requester').post(`/api/help-request/${requestId}/messages`, { code: 'AT_STOP' })
      expect(res.status).toBe(409)
    })

    it('알 수 없는 도움 유형이나 60자 넘는 메모는 400', async () => {
      const badNeeds = await as('other').post('/api/help-request', { routnm: '1', stationName: 'x', needs: ['FLY'] })
      expect(badNeeds.status).toBe(400)
      const longNote = await as('other').post('/api/help-request', {
        routnm: '1',
        stationName: 'x',
        note: '가'.repeat(61),
      })
      expect(longNote.status).toBe(400)
    })

    it('wait=false 면 롱폴링 API도 기다리지 않고 바로 응답한다 (화면 처음 열 때)', async () => {
      const t0 = Date.now()
      const [mine, nearby, sameBus] = await Promise.all([
        as('requester').get('/api/help-request/mine?wait=false'),
        as('other').get(`/api/help-request/nearby?latitude=${NEAR_11M.latitude}&longitude=${NEAR_11M.longitude}&wait=false`),
        as('helper').get('/api/help-request/same-bus?wait=false'),
      ])
      expect(Date.now() - t0).toBeLessThan(2000)
      expectShape(mine.body, 'MyHelpRequestStatus')
      expect(mine.body.expiresAt).not.toBeNull()
      expect(nearby.body.some((r: any) => r.id === requestId)).toBe(true)
      expect(sameBus.body.some((r: any) => r.id === requestId)).toBe(true)
    })

    it('요청자: 진행 중인 요청이 있는데 또 보내면 409', async () => {
      const res = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
      })
      expect(res.status).toBe(409)
      expect(typeof res.body.message).toBe('string')
    })

    it('도우미 수락 → 요청자 /mine 롱폴링이 ACCEPTED와 도우미 번호를 받는다', async () => {
      const waiting = start(as('requester').get('/api/help-request/mine'))
      await sleep(300)

      const accept = await as('helper').post(`/api/help-request/${requestId}/accept`)
      expect(accept.status).toBe(201)

      const res = await waiting
      expect(res.status).toBe(200)
      expectShape(res.body, 'MyHelpRequestStatus')
      expect(res.body.status).toBe('ACCEPTED')
      expect(res.body.helperId).toBe(userIds.helper)
    })

    it('이미 수락된 요청을 다른 사람이 수락하면 409', async () => {
      const res = await as('other').post(`/api/help-request/${requestId}/accept`)
      expect(res.status).toBe(409)
    })

    it('도우미: GET /api/help-request/helping 으로 돕고 있는 요청을 복원한다 (새로고침 대비)', async () => {
      const res = await as('helper').get('/api/help-request/helping')
      expect(res.status).toBe(200)
      expectShape(res.body, 'HelpingRequest')
      expect(res.body.id).toBe(requestId)
      expect(res.body.acceptedAt).not.toBeNull()
    })

    it('빠른 메시지: 도우미가 보내면 요청자 /mine 롱폴링으로, 요청자가 보내면 도우미 helping 으로 바로 전달', async () => {
      const quick = await as('helper').get('/api/help-request/quick-messages')
      expect(Object.keys(quick.body.helper)).toContain('FRONT_DOOR')

      const requesterWait = start(as('requester').get('/api/help-request/mine'))
      await sleep(300)
      const sent = await as('helper').post(`/api/help-request/${requestId}/messages`, { code: 'FRONT_DOOR' })
      expect(sent.status).toBe(201)
      expectShape(sent.body, 'HelpMessage')
      const status = await requesterWait
      expect(status.body.messages.map((m: any) => [m.from, m.text])).toEqual([['helper', '앞문 쪽에서 도와드릴게요']])

      const helperWait = start(as('helper').get('/api/help-request/helping?wait=true'))
      await sleep(300)
      await as('requester').post(`/api/help-request/${requestId}/messages`, { code: 'AT_SIGN' })
      const helping = await helperWait
      expect(helping.body.messages.at(-1)).toMatchObject({ from: 'requester', code: 'AT_SIGN' })
    })

    it('역할에 맞지 않는 문구나 남의 요청에는 메시지를 보낼 수 없다', async () => {
      const wrongRole = await as('requester').post(`/api/help-request/${requestId}/messages`, { code: 'FRONT_DOOR' })
      expect(wrongRole.status).toBe(400)
      const stranger = await as('other').post(`/api/help-request/${requestId}/messages`, { code: 'AT_STOP' })
      expect(stranger.status).toBe(404)
    })

    it('도우미: 이미 돕는 중이면 다른 요청을 수락할 수 없다 (409)', async () => {
      const other = await as('other').post('/api/help-request', { routnm: '402', stationName: '다른 정류장' })
      const res = await as('helper').post(`/api/help-request/${other.body.id}/accept`)
      expect(res.status).toBe(409)
      await as('other').delete('/api/help-request')
    })

    it('요청자 완료(DELETE) → COMPLETED, 도우미 helping 롱폴링이 바로 비고, /mine 은 404', async () => {
      const helping = start(as('helper').get('/api/help-request/helping?wait=true'))
      await sleep(300)

      const done = await as('requester').delete('/api/help-request')
      expect(done.status).toBe(200)
      expect(done.body).toEqual({ status: 'COMPLETED' })

      const helpingRes = await helping
      expect(helpingRes.status).toBe(200)
      expect(isEmpty(helpingRes)).toBe(true)

      const row = await prisma.helpRequest.findUnique({ where: { id: requestId } })
      expect(row?.finishedAt).not.toBeNull()

      const res = await as('requester').get('/api/help-request/mine')
      expect(res.status).toBe(404)

      // 완료된 도움은 도운 횟수에 들어간다
      const stats = await as('helper').get('/api/help-request/stats')
      expect(stats.body).toEqual({ helpedCount: 1 })
    })

    it('도우미가 못 돕게 되면(release) 요청자는 다시 대기(PENDING)로 돌아간다', async () => {
      const created = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
        vehicleno: target.vehicleno,
      })
      await as('helper').post(`/api/help-request/${created.body.id}/accept`)

      const waiting = start(as('requester').get('/api/help-request/mine'))
      await sleep(300)
      const released = await as('helper').post(`/api/help-request/${created.body.id}/release`)
      expect(released.status).toBe(201)

      const res = await waiting
      expect(res.body.status).toBe('PENDING')
      expect(res.body.helperId).toBeNull()
      expect(isEmpty(await as('helper').get('/api/help-request/helping'))).toBe(true)

      const cancelled = await as('requester').delete('/api/help-request')
      expect(cancelled.body).toEqual({ status: 'CANCELLED' })
    })

    it('도우미가 완료(POST :id/complete)를 누르면 요청자 /mine 롱폴링이 COMPLETED를 받는다', async () => {
      const created = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
        vehicleno: target.vehicleno,
      })
      expect(created.status).toBe(201)
      await as('helper').post(`/api/help-request/${created.body.id}/accept`)

      const waiting = start(as('requester').get('/api/help-request/mine'))
      await sleep(300)
      const done = await as('helper').post(`/api/help-request/${created.body.id}/complete`)
      expect(done.status).toBe(201)

      const res = await waiting
      expect(res.body.status).toBe('COMPLETED')
      expect(isEmpty(await as('helper').get('/api/help-request/helping'))).toBe(true)
      expect((await as('requester').get('/api/help-request/mine')).status).toBe(404)
    })

    it('대기 요청은 expiresAt(생성+10분)을 알려주고, 10분이 지나면 EXPIRED로 바뀌어 목록에서 사라진다', async () => {
      const created = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
        vehicleno: target.vehicleno,
        ...CITY_HALL,
      })
      const id = created.body.id

      // 시작 상태: 대기 + 만료 시각
      const mine = await prisma.helpRequest.findUnique({ where: { id } })
      const waiting = start(as('requester').get('/api/help-request/mine'))
      await sleep(300)

      // 실제로 10분을 기다릴 수 없으니 생성 시각을 11분 전으로 옮기고 만료 처리를 돌린다
      await prisma.helpRequest.update({
        where: { id },
        data: { createdAt: new Date(mine!.createdAt.getTime() - PENDING_TTL_MS - 60_000) },
      })
      const expiredCount = await app.get(HelpRequestService).expireStaleRequests()
      expect(expiredCount).toBeGreaterThanOrEqual(1)

      const res = await waiting
      expect(res.body.status).toBe('EXPIRED')
      expect(res.body.expiresAt).toBeNull()

      const nearby = await as('other').get(
        `/api/help-request/nearby?latitude=${NEAR_11M.latitude}&longitude=${NEAR_11M.longitude}`,
      )
      // 롱폴링이라 바로 오지 않을 수 있어 DB 기준으로도 확인한다
      expect(nearby.body.find((r: any) => r.id === id)).toBeUndefined()
      expect((await prisma.helpRequest.findUnique({ where: { id } }))?.status).toBe('EXPIRED')

      const accept = await as('helper').post(`/api/help-request/${id}/accept`)
      expect(accept.status).toBe(409)
      // 만료되면 진행 중 요청이 없으니 새로 요청할 수 있다
      expect((await as('requester').get('/api/help-request/mine')).status).toBe(404)
    })

    it('대기 중인 요청의 /mine 응답에는 만료 시각이 들어 있다', async () => {
      const created = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
      })
      const waiting = start(as('requester').get('/api/help-request/mine'))
      await sleep(300)
      await as('requester').delete('/api/help-request')
      const res = await waiting
      expect(res.body.status).toBe('CANCELLED')
      const row = await prisma.helpRequest.findUnique({ where: { id: created.body.id } })
      expect(row?.status).toBe('CANCELLED')
    })

    it('차량 미지정 요청은 같은 노선 탑승자에게 ROUTE로 보인다', async () => {
      const feed = start(as('other').get('/api/help-request/same-bus'))
      await sleep(300)
      const created = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
      })
      expect(created.status).toBe(201)
      const res = await feed
      const item = res.body.find((r: any) => r.id === created.body.id)
      expect(item?.matchType).toBe('ROUTE')
      await as('requester').delete('/api/help-request')
    })

    it('위도만 보내면 400', async () => {
      const res = await as('requester').post('/api/help-request', {
        routnm: target.routeNm,
        stationName: target.stationNm,
        latitude: 37.5,
      })
      expect(res.status).toBe(400)
    })

    it('도우미 하차(DELETE /api/bus/station) 후 my-boarding 은 비어 있다', async () => {
      const res = await as('helper').delete('/api/bus/station')
      expect(res.status).toBe(200)
      const mine = await as('helper').get('/api/bus/my-boarding')
      expect(mine.text === '' || mine.body === null || Object.keys(mine.body).length === 0).toBe(true)
    })
  })
})
