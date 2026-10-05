import { parseOdsayPlans, RouteService } from './route.service'
import { externalHttpClient } from 'src/lib/util/external-http'
import { externalApiCallCounter } from 'src/lib/util/api-call-counter'
import { BusStopApiService } from 'src/api/bus-stop-api/bus-stop-api.service'
import { TrafficService } from 'src/traffic/traffic.service'

// 통제 판정은 traffic.service.spec.ts에서 따로 검증한다. 여기서는 그대로 돌려준다
const noTraffic = { annotate: async (plans: unknown) => plans } as unknown as TrafficService

// ODsay searchPubTransPathT 문서 구조를 따른 샘플: 걷기 → 402번 → 걷기(환승) → 7016번 → 걷기
const odsayTransfer = {
  result: {
    path: [
      {
        pathType: 2,
        info: { totalTime: 34, payment: 1500, busTransitCount: 2, totalWalk: 360 },
        subPath: [
          { trafficType: 3, distance: 120, sectionTime: 2 },
          {
            trafficType: 2,
            distance: 1800,
            sectionTime: 6,
            stationCount: 2,
            lane: [{ busNo: '402', type: 11, busID: 1 }],
            startName: '시청앞',
            startX: 126.9779,
            startY: 37.5663,
            startArsID: '01-001',
            endName: '광화문',
            endArsID: '01-003',
            passStopList: { stations: [{ stationName: '시청앞', arsID: '01-001' }, { stationName: '서울광장' }, { stationName: '광화문', arsID: '01-003' }] },
          },
          { trafficType: 3, distance: 90, sectionTime: 2 },
          {
            trafficType: 2,
            distance: 5200,
            sectionTime: 22,
            stationCount: 7,
            lane: [{ busNo: '7016', type: 11 }, { busNo: '7021', type: 11 }],
            startName: '광화문.정부서울청사',
            startX: 126.9768,
            startY: 37.5704,
            endName: '이대입구',
            passStopList: { stations: [{ stationName: '광화문.정부서울청사' }, { stationName: '이대입구' }] },
          },
          { trafficType: 3, distance: 0, sectionTime: 0 },
        ],
      },
    ],
  },
}

describe('길찾기: ODsay 응답 해석', () => {
  it('버스 → 걷기(환승) → 버스 구간을 순서대로 모두 남기고 환승 횟수를 센다', () => {
    const [plan] = parseOdsayPlans(odsayTransfer)
    expect(plan.transferCount).toBe(1)
    expect(plan.totalMinutes).toBe(34)
    expect(plan.walkMinutes).toBe(4) // 0분 걷기 구간은 버린다
    expect(plan.legs.map((l) => l.type)).toEqual(['WALK', 'BUS', 'WALK', 'BUS'])
    const [first, second] = plan.legs.filter((l) => l.type === 'BUS') as any[]
    expect(first).toMatchObject({ busNos: ['402'], startArsId: '01001', endArsId: '01003', stationCount: 2 })
    expect(first.stops).toEqual(['시청앞', '서울광장', '광화문'])
    expect(first.stopArsIds).toEqual(['01001', null, '01003']) // 통제 정류장 대조용, 번호가 없으면 null
    expect(second.busNos).toEqual(['7016', '7021']) // 같은 구간을 가는 여러 노선
    expect(second.startArsId).toBeNull() // 정류장 번호가 없으면 서비스가 주변 정류장으로 채운다
  })

  it('출발·도착이 너무 가깝거나(-98) 결과 없음(-99)은 빈 경로', () => {
    expect(parseOdsayPlans({ error: { code: '-98', msg: '출, 도착지가 700m이내입니다.' } })).toEqual([])
    expect(parseOdsayPlans({ error: [{ code: '-99', message: '검색결과가 없습니다.' }] })).toEqual([])
  })

  it('키 인증 실패 등은 사용자용 안내(503)로 바꾼다', () => {
    expect(() => parseOdsayPlans({ error: [{ code: '500', message: '[ApiKeyAuthFailed] ApiKey authentication failed.' }] })).toThrow(
      '길찾기 서비스에 연결하지 못했어요',
    )
  })

  it('한도 초과로 보이는 응답은 한도 안내(429)로 바꾼다', () => {
    try {
      parseOdsayPlans({ error: [{ code: '429', message: 'Daily call limit exceeded' }] })
      throw new Error('에러가 나야 함')
    } catch (e: any) {
      expect(e.getStatus()).toBe(429)
      expect(e.message).toContain('한도를 다 썼어요')
    }
  })
})

describe('길찾기: ODsay 일일 한도', () => {
  let get: jest.SpyInstance
  beforeEach(() => {
    delete process.env.ROUTE_API_MOCK
    process.env.ODSAY_DAILY_LIMIT = '2'
    get = jest.spyOn(externalHttpClient, 'get').mockResolvedValue({ data: odsayTransfer })
  })
  afterEach(() => {
    get.mockRestore()
    delete process.env.ODSAY_DAILY_LIMIT
  })

  it('한도만큼만 ODsay를 부르고, 그 뒤에는 부르지 않고 한도 안내를 준다 (같은 경로 캐시는 세지 않음)', async () => {
    const service = new RouteService({ getNearbyStations: async () => [] } as unknown as BusStopApiService, noTraffic)
    const from = { latitude: 37.5663, longitude: 126.9779 }
    await service.searchPlans(from, { latitude: 37.1, longitude: 127.1 })
    await service.searchPlans(from, { latitude: 37.1, longitude: 127.1 }) // 캐시
    await service.searchPlans(from, { latitude: 37.2, longitude: 127.2 })
    await expect(service.searchPlans(from, { latitude: 37.3, longitude: 127.3 })).rejects.toThrow('한도를 다 썼어요')
    expect(get).toHaveBeenCalledTimes(2)
    expect(service.getOdsayUsage()).toMatchObject({ count: 2, limit: 2 })
  })
})

describe('길찾기: 외부 호출 최적화', () => {
  let get: jest.SpyInstance
  const busStop = { getNearbyStations: jest.fn(async () => [{ arsId: '01002', stationId: 'X', stationNm: '광화문.정부서울청사', distanceMeters: 30 }]) }

  beforeEach(() => {
    delete process.env.BUS_API_MOCK
    externalApiCallCounter.reset()
    busStop.getNearbyStations.mockClear()
    get = jest.spyOn(externalHttpClient, 'get').mockImplementation(async () => {
      await new Promise((r) => setTimeout(r, 20))
      return { data: odsayTransfer }
    })
  })
  afterEach(() => get.mockRestore())

  it('같은 출발·도착 경로를 5명이 동시에 찾아도 ODsay 호출은 1번, 빠진 정류장 번호는 이름이 같은 주변 정류장으로 채운다', async () => {
    const service = new RouteService(busStop as unknown as BusStopApiService, noTraffic)
    const from = { latitude: 37.5663, longitude: 126.9779 }
    const to = { latitude: 37.5568, longitude: 126.9456 }
    const results = await Promise.all(Array.from({ length: 5 }, () => service.searchPlans(from, to)))
    expect(externalApiCallCounter.snapshot()).toEqual({ searchPubTransPathT: 1 })
    const second = results[0].plans[0].legs.filter((l) => l.type === 'BUS')[1] as any
    expect(second.startArsId).toBe('01002')
    expect(busStop.getNearbyStations).toHaveBeenCalledTimes(1)
  })
})
