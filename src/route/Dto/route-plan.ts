/** 목적지 검색 결과 (카카오 장소 검색) */
export interface PlaceResult {
  name: string
  address: string
  latitude: number
  longitude: number
}

export interface WalkLeg {
  type: 'WALK'
  minutes: number
  distanceMeters: number
}

export interface BusLeg {
  type: 'BUS'
  busNos: string[] // 이 구간에서 탈 수 있는 노선들 (같은 구간을 가는 버스가 여러 개일 수 있다)
  startName: string // 타는 정류장
  startArsId: string | null // 서울 정류장 번호 (도착 정보·도움 요청 연결용)
  startLatitude: number
  startLongitude: number
  endName: string // 내리는 정류장
  endArsId: string | null
  stationCount: number // 몇 정류장 가는지
  minutes: number
  stops: string[] // 지나는 정류장 이름 (타는 곳 ~ 내리는 곳)
  stopArsIds: (string | null)[] // stops와 같은 순서의 정류장 번호 (통제 정류장과 대조용, 모르면 null)
}

export type RouteLeg = WalkLeg | BusLeg

/** 통제 정류장과 만난 곳 하나 */
export interface ControlHit {
  arsId: string
  stationName: string
  role: 'BOARD' | 'ALIGHT' | 'PASS' // 타는 곳 / 내리는 곳 / 지나는 곳
  busNos: string[]
  notice: 'DETOUR' | 'WARNING'
  grade: 'CONFIRMED' | 'ESTIMATED'
  road: string
  originalText: string // 통제 원문 (그대로 보여 준다)
  endsAt: string
  /** 타는 곳·내리는 곳이 정류장 쪽 바깥(하위) 차로 통제 구간: 버스가 정류장에 바짝 붙어 서지 못할 수 있어 승하차 주의 */
  curbLane: boolean
}

/** 경로 후보의 통제 판정. NORMAL이 먼저, DETOUR(우회 추천)는 뒤로 정렬된다 */
export interface PlanControl {
  level: 'NORMAL' | 'WARNING' | 'DETOUR'
  hits: ControlHit[]
}

/** 출발지 → 목적지 버스 경로 하나 (버스↔버스 환승 포함) */
export interface RoutePlan {
  totalMinutes: number
  transferCount: number // 환승 횟수 = 버스 구간 수 - 1
  walkMinutes: number
  fare: number
  legs: RouteLeg[]
  control?: PlanControl // 진행 중인 통제와 대조한 결과 (응답 직전에 붙인다)
}
