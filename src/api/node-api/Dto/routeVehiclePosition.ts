export interface RouteVehiclePosition {
  vehicleno: string // 차량번호
  currentStationId: string // 최근 정차/통과한 정류장 ID
  futureStationId: string // 다음 정류장 ID
  stopFlag: string // 정류장 정차 여부(1: 정차, 0: 운행 중)
}
