import { PlaceResult, RoutePlan } from '../Dto/route-plan'

/**
 * 카카오·ODsay 키가 없을 때(BUS_API_MOCK=true) 쓰는 테스트 데이터. 실제 경로가 아니다.
 * 정류장 번호는 서울 버스 테스트 데이터(bus-stop-api/mock)와 맞춰, 경로에서 바로 도착 정보·도움 요청으로 이어지게 했다.
 */
export const MOCK_PLACES: PlaceResult[] = [
  { name: '[테스트] 서울대학교병원', address: '서울 종로구 대학로 101', latitude: 37.5796, longitude: 126.999 },
  { name: '[테스트] 강남역', address: '서울 강남구 강남대로 396', latitude: 37.4979, longitude: 127.0276 },
  { name: '[테스트] 신촌역', address: '서울 서대문구 신촌로 90', latitude: 37.5551, longitude: 126.9368 },
  { name: '[테스트] 서울시청', address: '서울 중구 세종대로 110', latitude: 37.5663, longitude: 126.9779 },
]

export function mockSearchPlaces(query: string): PlaceResult[] {
  const q = query.replace(/\s/g, '')
  return MOCK_PLACES.filter((p) => p.name.replace(/\s/g, '').includes(q))
}

/** 목적지와 상관없이 "바로 가는 경로 1개 + 버스↔버스 환승 경로 1개"를 돌려준다 */
export function mockRoutePlans(destinationName: string): RoutePlan[] {
  return [
    {
      totalMinutes: 28,
      transferCount: 0,
      walkMinutes: 7,
      fare: 1500,
      legs: [
        { type: 'WALK', minutes: 2, distanceMeters: 120 },
        {
          type: 'BUS',
          busNos: ['140'],
          startName: '[테스트] 시청앞',
          startArsId: '01001',
          startLatitude: 37.5663,
          startLongitude: 126.9779,
          endName: '[테스트] 강남역',
          endArsId: '02001',
          stationCount: 9,
          minutes: 21,
          stops: ['[테스트] 시청앞', '[테스트] 남대문', '[테스트] 한남대교', '[테스트] 신사역', '[테스트] 강남역'],
          stopArsIds: ['01001', null, null, null, '02001'],
        },
        { type: 'WALK', minutes: 5, distanceMeters: 340 },
      ],
    },
    {
      totalMinutes: 34,
      transferCount: 1,
      walkMinutes: 6,
      fare: 1500,
      legs: [
        { type: 'WALK', minutes: 2, distanceMeters: 120 },
        {
          type: 'BUS',
          busNos: ['402'],
          startName: '[테스트] 시청앞',
          startArsId: '01001',
          startLatitude: 37.5663,
          startLongitude: 126.9779,
          endName: '[테스트] 광화문',
          endArsId: '01003',
          stationCount: 2,
          minutes: 6,
          stops: ['[테스트] 시청앞', '[테스트] 서울광장', '[테스트] 광화문'],
          stopArsIds: ['01001', null, '01003'],
        },
        { type: 'WALK', minutes: 2, distanceMeters: 90 },
        {
          type: 'BUS',
          busNos: ['7016'],
          startName: '[테스트] 신촌오거리',
          startArsId: '03001',
          startLatitude: 37.5704,
          startLongitude: 126.9768,
          endName: destinationName,
          endArsId: null,
          stationCount: 7,
          minutes: 22,
          stops: ['[테스트] 신촌오거리', '[테스트] 서대문', '[테스트] 이대입구', destinationName],
          stopArsIds: ['03001', null, null, null],
        },
        { type: 'WALK', minutes: 2, distanceMeters: 150 },
      ],
    },
  ]
}
