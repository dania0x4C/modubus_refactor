export interface CreateHelpRequestDto {
  routnm: string // 탑승 예정 버스 노선번호
  stationName: string // 탑승 예정 정류장 이름
  vehicleno?: string // 탑승 예정 차량번호 (동일 버스 매칭용, 선택)
  latitude?: number // 요청 시점 요청자의 위도 (지오펜싱 매칭용, 선택)
  longitude?: number // 요청 시점 요청자의 경도 (지오펜싱 매칭용, 선택)
  needs?: string[] // 필요한 도움 유형 (Require 값, 선택)
  note?: string // 인상착의 메모 (60자 이내, 선택)
}
