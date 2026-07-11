export interface CreateHelpRequestDto {
  routnm: string // 탑승 예정 버스 노선번호
  stationName: string // 탑승 예정 정류장 이름
  latitude: number // 요청 시점 요청자의 위도
  longitude: number // 요청 시점 요청자의 경도
}
