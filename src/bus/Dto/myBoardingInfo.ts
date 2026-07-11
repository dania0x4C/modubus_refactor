export interface MyBoardingInfo {
  busId: number
  vehicleno: string
  routnm: string
  startStation: string
  endStation: string
  boarded: boolean
  boardedAt: Date | null
}
