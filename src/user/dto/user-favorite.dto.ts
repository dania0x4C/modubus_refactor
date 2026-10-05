export class UserFavoriteDto {
  routnm: string // 버스(노선) 번호
  startNodeId: string // 시작(출발) 정류장 ID
  endNodeId: string // 끝(도착) 정류장 ID
  stationName?: string // 시작 정류장 이름 (앱 표시용, 선택)
}
