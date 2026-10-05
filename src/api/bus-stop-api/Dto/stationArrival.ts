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
  // 동일 버스 매칭 키: 차량번호가 있으면 차량번호, 없으면 차량 ID(vehId).
  // 실제 서울 API(2026-10 확인)는 도착 정보에 차량번호(plainNo)를 비워 주는 경우가 많아 차량 ID로 대신한다.
  // 둘 다 없으면(출발대기 등) null → 같은 노선으로 매칭한다.
  vehicleno: string | null
  plateNo: string | null // 화면 표시용 차량번호 (없을 수 있음)
  lowFloor: boolean // 저상버스 여부
}

/** 정류장 이름 검색 결과 (서울 getStationByName) */
export interface StationSearchResult {
  arsId: string
  stationId: string
  stationNm: string
}
