import { Require } from '@prisma/client'

export interface Passenger {
  userId: number
  startStation: string
  endStation: string
  requires: Require[]
  /// BLE 비콘 감지를 통해 실제 물리적 탑승이 확인되었는지 여부
  boarded: boolean
}
