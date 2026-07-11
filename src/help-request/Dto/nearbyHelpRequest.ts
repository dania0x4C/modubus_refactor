import { HelpRequestStatus } from '@prisma/client'

export interface NearbyHelpRequest {
  id: number
  routnm: string
  stationName: string
  distanceMeters: number
  status: HelpRequestStatus
}

export interface MyHelpRequestStatus {
  id: number
  status: HelpRequestStatus
  helperId: number | null
}
