/** 주변 정류장 (서울 getStationByPos) */
export interface NearbyStation {
  arsId: string // 정류소 고유번호 (5자리, 도착정보 조회 키)
  stationId: string // 정류소 ID
  stationNm: string // 정류소 이름
  distanceMeters: number // 요청 좌표로부터의 거리
}

/** 정류장 도착 예정 버스 (서울 getStationByUid의 노선별 1행) */
export interface StationArrival {
  routeNm: string // 노선 번호 (예: 140)
  busRouteId: string // 노선 ID
  stId: string // 정류소 ID
  stationNm: string // 정류소 이름
  staOrd: string // 노선 내 정류소 순번
  direction: string // 진행 방향 (다음 주요 정류장)
  first: ArrivingBus | null // 첫 번째 도착 예정 버스
  second: ArrivingBus | null // 두 번째 도착 예정 버스
}

export interface ArrivingBus {
  arrmsg: string // 도착 안내 문구 (예: "3분후[2번째 전]")
  vehicleno: string // 차량번호 (예: 서울74사5366), 동일 버스 도움 요청 매칭 키
  lowFloor: boolean // 저상버스 여부
}

/** 정류장 이름 검색 결과 (서울 getStationByName) */
export interface StationSearchResult {
  arsId: string
  stationId: string
  stationNm: string
}
