import { Passenger } from './passengers'

export interface StationInfo {
  currentStationId: string | null // 현재(직전 도착) 정류장
  futureStationId: string | null // 다음 정류장
}

export interface UpcomingStationSummary {
  station: string
  stationId: string
  boardingCount: number // 해당 정류장에서 탑승 예정인 인원 수
  alightingCount: number // 해당 정류장에서 하차 예정인 인원 수
}

export interface BoardingInfo {
  station: StationInfo
  passengers: Passenger[] // 현재 버스의 전체 탑승자(예약 포함) 목록
  upcomingPassengers: UpcomingStationSummary[] // 다음 정류장부터의 탑승/하차 예정 요약
}
