import { NearbyStation, StationArrival, StationSearchResult } from '../Dto/stationArrival'

/**
 * 서울 버스 API 키가 없을 때(BUS_API_MOCK=true) 앱 개발용으로 쓰는 고정 테스트 데이터.
 * 실제 데이터가 아니므로 응답에 isMock 표시를 붙여 화면에서 구분할 수 있게 한다.
 * 정류장 이름은 서울시청 주변을 흉내냈을 뿐이고 도착 시간·차량번호는 임의값이다.
 */
export const MOCK_NEARBY_STATIONS: NearbyStation[] = [
  { arsId: '01001', stationId: 'MOCK-ST-1', stationNm: '[테스트] 시청앞', distanceMeters: 42 },
  { arsId: '01002', stationId: 'MOCK-ST-2', stationNm: '[테스트] 서울광장', distanceMeters: 118 },
  { arsId: '01003', stationId: 'MOCK-ST-3', stationNm: '[테스트] 광화문', distanceMeters: 265 },
]

// 검색용 테스트 정류장 (주변 정류장 + 다른 동네 몇 곳)
const MOCK_SEARCHABLE_STATIONS: StationSearchResult[] = [
  ...MOCK_NEARBY_STATIONS.map(({ arsId, stationId, stationNm }) => ({ arsId, stationId, stationNm })),
  { arsId: '02001', stationId: 'MOCK-ST-4', stationNm: '[테스트] 강남역' },
  { arsId: '02002', stationId: 'MOCK-ST-5', stationNm: '[테스트] 강남역.강남역사거리' },
  { arsId: '03001', stationId: 'MOCK-ST-6', stationNm: '[테스트] 신촌오거리' },
]

export function mockSearchStations(query: string): StationSearchResult[] {
  const q = query.replace(/\s/g, '')
  return MOCK_SEARCHABLE_STATIONS.filter((s) => s.stationNm.replace(/\s/g, '').includes(q))
}

const arrivals = (stId: string, stationNm: string): StationArrival[] => [
  {
    routeNm: '140',
    busRouteId: 'MOCK-R-140',
    stId,
    stationNm,
    staOrd: '21',
    direction: '도봉산 방면',
    first: { arrmsg: '2분후[1번째 전]', vehicleno: '테스트74사0140', plateNo: '테스트74사0140', lowFloor: true },
    second: { arrmsg: '11분후[5번째 전]', vehicleno: '테스트74사1140', plateNo: '테스트74사1140', lowFloor: false },
  },
  {
    routeNm: '402',
    busRouteId: 'MOCK-R-402',
    stId,
    stationNm,
    staOrd: '14',
    direction: '장지공영차고지 방면',
    first: { arrmsg: '5분후[2번째 전]', vehicleno: '테스트74사0402', plateNo: '테스트74사0402', lowFloor: true },
    second: null,
  },
  {
    routeNm: '7016',
    busRouteId: 'MOCK-R-7016',
    stId,
    stationNm,
    staOrd: '9',
    direction: '상명대 방면',
    first: { arrmsg: '곧 도착', vehicleno: '테스트70사7016', plateNo: '테스트70사7016', lowFloor: false },
    second: { arrmsg: '18분후[7번째 전]', vehicleno: '테스트70사1716', plateNo: '테스트70사1716', lowFloor: true },
  },
]

export function mockArrivals(arsId: string): StationArrival[] {
  const station =
    MOCK_SEARCHABLE_STATIONS.find((s) => s.arsId === arsId) ?? MOCK_SEARCHABLE_STATIONS[0]
  return arrivals(station.stationId, station.stationNm)
}
