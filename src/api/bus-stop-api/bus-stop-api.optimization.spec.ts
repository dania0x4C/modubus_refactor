import { BusStopApiService } from './bus-stop-api.service'
import { externalHttpClient } from 'src/lib/util/external-http'
import { externalApiCallCounter } from 'src/lib/util/api-call-counter'

/**
 * 앱용으로 추가한 서울 버스 API 호출이 기존 최적화 방식(TTL 캐시 + in-flight 공유 + 호출량 계측)을 따르는지 검증한다.
 * 외부 API는 가짜 응답으로 바꿔 실제 호출 없이 "외부 호출 횟수"만 센다.
 */
describe('BusStopApiService 외부 호출 최적화', () => {
  const ok = (itemList: unknown[]) => ({ data: { msgHeader: { headerCd: '0' }, msgBody: { itemList } } })
  let get: jest.SpyInstance

  beforeEach(() => {
    delete process.env.BUS_API_MOCK
    externalApiCallCounter.reset()
    get = jest.spyOn(externalHttpClient, 'get').mockImplementation(async (url: string) => {
      await new Promise((r) => setTimeout(r, 20)) // 동시 요청이 겹치도록 응답을 조금 늦춘다
      if (url.includes('getStationByUid')) {
        return ok([{ rtNm: '140', busRouteId: 'R', stId: 'S', stNm: '시청앞', staOrd: '1', adirection: '도봉산', arrmsg1: '2분후', plainNo1: '서울74사0140', busType1: '1', arrmsg2: '', plainNo2: ' ', busType2: '0' }])
      }
      if (url.includes('getStationByName')) return ok([{ arsId: '02001', stId: 'S2', stNm: '강남역' }])
      return ok([{ arsId: '01001', stationId: 'S1', stationNm: '시청앞', dist: '42' }])
    })
  })

  afterEach(() => get.mockRestore())

  it('같은 정류장 도착 정보를 5명이 동시에 조회해도 외부 호출은 1번 (캐시 스탬피드 방지)', async () => {
    const service = new BusStopApiService()
    await Promise.all(Array.from({ length: 5 }, () => service.getStationArrivals('01001')))
    expect(externalApiCallCounter.snapshot()).toEqual({ getStationByUid: 1 })
  })

  it('도착 정보는 5초 TTL 안에서는 다시 호출하지 않는다', async () => {
    const service = new BusStopApiService()
    await service.getStationArrivals('01001')
    await service.getStationArrivals('01001')
    expect(externalApiCallCounter.snapshot().getStationByUid).toBe(1)
  })

  it('주변 정류장: 11m 이내로 미세하게 다른 좌표는 같은 캐시를 쓴다', async () => {
    const service = new BusStopApiService()
    await Promise.all([
      service.getNearbyStations(37.56631, 126.97791),
      service.getNearbyStations(37.56634, 126.97789),
      service.getNearbyStations(37.56632, 126.9779),
    ])
    expect(externalApiCallCounter.snapshot()).toEqual({ getStationByPos: 1 })
  })

  it('정류장 검색: 같은 검색어 동시 요청·반복 요청 모두 외부 호출 1번', async () => {
    const service = new BusStopApiService()
    await Promise.all(Array.from({ length: 5 }, () => service.searchStations('강남')))
    await service.searchStations('강남')
    expect(externalApiCallCounter.snapshot()).toEqual({ getStationByName: 1 })
  })

  it('실제 응답처럼 차량번호가 비어 있으면 차량 ID를 매칭 키로 쓰고, 운행종료는 뺀다', async () => {
    get.mockResolvedValueOnce(
      ok([
        { rtNm: '종로09', busRouteId: 'R', stId: 'S', stNm: '시청역', staOrd: '9', adirection: '남대문', arrmsg1: '3분후[2번째 전]', plainNo1: null, vehId1: '100900111', busType1: '0', arrmsg2: '출발대기', plainNo2: null, vehId2: '0', busType2: '0' },
        { rtNm: '종로11', busRouteId: 'R2', stId: 'S', stNm: '시청역', staOrd: '9', adirection: '서울역', arrmsg1: '운행종료', plainNo1: null, vehId1: '0', busType1: '0', arrmsg2: '운행종료', plainNo2: null, vehId2: '0', busType2: '0' },
      ]),
    )
    const [a, b] = await new BusStopApiService().getStationArrivals('02503')
    expect(a.first).toEqual({ arrmsg: '3분후[2번째 전]', vehicleno: '100900111', plateNo: null, lowFloor: false })
    expect(a.second).toEqual({ arrmsg: '출발대기', vehicleno: null, plateNo: null, lowFloor: false })
    expect(b.first).toBeNull()
  })

  it('서울 API가 HTTP 200에 실패 헤더를 주면 명확한 에러로 바꾼다', async () => {
    get.mockResolvedValueOnce({ data: { msgHeader: { headerCd: '7', headerMsg: '인증 실패' } } })
    const service = new BusStopApiService()
    await expect(service.getStationArrivals('99999')).rejects.toThrow('서울 버스 API 응답 오류')
  })
})
