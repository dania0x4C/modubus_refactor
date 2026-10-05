import { HelpRequestStatus, Require } from '@prisma/client'

/** 도우미가 알아야 할 요청 정보 (목록 카드·진행 중 화면 공통) */
export interface HelpRequestDetail {
  needs: Require[] // 필요한 도움 유형
  note: string | null // 인상착의 메모
  createdAt: Date // 요청 시각 ("N분 전" 표시용)
}

export interface HelpMessageView {
  id: number
  code: string
  text: string
  from: 'requester' | 'helper'
  createdAt: Date
}

export interface NearbyHelpRequest extends HelpRequestDetail {
  id: number
  routnm: string
  stationName: string
  distanceMeters: number
  status: HelpRequestStatus
}

/** VEHICLE: 같은 차량번호로 매칭, ROUTE: 차량 미지정 요청을 같은 노선번호로 매칭 */
export type SameBusMatchType = 'VEHICLE' | 'ROUTE'

export interface SameBusHelpRequest extends HelpRequestDetail {
  id: number
  routnm: string
  vehicleno: string | null
  stationName: string
  matchType: SameBusMatchType
  status: HelpRequestStatus
}

export interface MyHelpRequestStatus {
  id: number
  status: HelpRequestStatus
  helperId: number | null
  expiresAt: Date | null // 대기 중일 때 자동 만료 시각
  messages: HelpMessageView[] // 도우미와 주고받은 빠른 메시지
}

/** 내가 도우미로 수락해 진행 중인 요청 */
export interface HelpingRequest extends HelpRequestDetail {
  id: number
  routnm: string
  vehicleno: string | null
  stationName: string
  acceptedAt: Date | null
  messages: HelpMessageView[]
}
