import { Injectable } from '@nestjs/common'
import { PrismaClient } from '@prisma/client'
import { TtlCache } from 'src/lib/util/ttl-cache'
import { BusLeg, ControlHit, PlanControl, RoutePlan } from 'src/route/Dto/route-plan'

const ACTIVE_TTL_MS = 60 * 1000 // 통제 목록은 분석 배치가 갱신한다. 길찾기마다 DB를 읽지 않도록 1분 재사용

/** 진행 중인 통제의 영향 정류장 하나 (정류장 번호로 찾는다) */
export interface ActiveControlStop {
  arsId: string
  stationName: string
  notice: 'DETOUR' | 'WARNING'
  grade: 'CONFIRMED' | 'ESTIMATED'
  road: string
  originalText: string
  endsAt: string
  /** 통제 구간을 지나는 노선 번호. 비어 있으면 노선을 가리지 않는다 (예전 분석 결과) */
  routes: string[]
  /** 2단계 운행 확인으로 정해진 노선별 안내. 없는 노선은 notice를 따른다 */
  noticeByRoute: Record<string, 'DETOUR' | 'WARNING'>
  /** 정류장이 붙어 있는 바깥(하위) 차로 통제 구간 위의 정류장: 버스는 지나가도 정류장에 바짝 붙어 서지 못할 수 있다 */
  curbLane: boolean
}

/** 원문의 "하위 1개차로", "하위차로" 등: 가장 바깥 차로(정류장 쪽) 통제 */
const CURB_LANE = /하위\s*\d*\s*개?\s*차로/

/** 차로 통제이고, 원문이 바깥(하위) 차로를 가리키며, 정류장이 통제 구간 위(경계 아님)일 때 */
export function isCurbLane(closure: string, originalText: string, boundary: boolean): boolean {
  return closure === '차로' && !boundary && CURB_LANE.test(originalText)
}

/** 요일·시간대 (KST). AI가 원문 시간 표현을 바꾸고 코드 검사를 통과한 것만 분석 배치가 저장한다 */
export interface ControlSchedule {
  slots: { days: string[]; start: string; end: string }[]
}

const DAYS = ['일', '월', '화', '수', '목', '금', '토']

/**
 * 지금(KST)이 요일·시간대 안인가. 일정이 없으면 기간 전체가 통제.
 * 공휴일 목록이 없으므로 '공휴일' 칸은 쓰지 않는다 → 공휴일에는 그 요일 규칙으로 판정 (한계, 문서에 기록)
 */
export function inSchedule(value: unknown, now: Date): boolean {
  const schedule = value as ControlSchedule | null
  if (!schedule?.slots?.length) return true
  const kst = new Date(now.getTime() + 9 * 60 * 60 * 1000)
  const day = DAYS[kst.getUTCDay()]
  const hm = `${String(kst.getUTCHours()).padStart(2, '0')}:${String(kst.getUTCMinutes()).padStart(2, '0')}`
  return schedule.slots.some((sl) => sl.days.includes(day) && sl.start <= hm && hm < sl.end)
}

type Operation = Record<string, { verdict: string; notice: 'DETOUR' | 'WARNING' | null }>

function noticeByRoute(operation: unknown): Record<string, 'DETOUR' | 'WARNING'> {
  const out: Record<string, 'DETOUR' | 'WARNING'> = {}
  for (const [no, v] of Object.entries((operation ?? {}) as Operation)) if (v?.notice) out[no] = v.notice
  return out
}

/**
 * AX 분석 결과(TrafficControl)를 길찾기에 붙인다. 무거운 계산은 분석 배치(ax/)가 미리 끝냈고,
 * 여기서는 진행 중인 통제의 영향 정류장 목록과 경로 후보의 정류장 번호를 대조만 한다.
 */
@Injectable()
export class TrafficService {
  private readonly activeCache = new TtlCache<'active', Map<string, ActiveControlStop[]>>(ACTIVE_TTL_MS)

  constructor(private readonly prisma: PrismaClient) {}

  /** 지금 진행 중이고 사용자에게 보여 줄 수 있는(확정·추정) 통제의 영향 정류장, 정류장 번호별 */
  async getActiveStops(now = new Date()): Promise<Map<string, ActiveControlStop[]>> {
    return this.activeCache.getOrFetch('active', async () => {
      const controls = await this.prisma.trafficControl.findMany({
        where: {
          grade: { in: ['CONFIRMED', 'ESTIMATED'] },
          clearedAt: null,
          startsAt: { lte: now },
          endsAt: { gte: now },
        },
        include: { stops: true },
      })
      const index = new Map<string, ActiveControlStop[]>()
      for (const c of controls.filter((c) => inSchedule(c.schedule, now))) {
        for (const s of c.stops) {
          const entry: ActiveControlStop = {
            arsId: s.arsId,
            stationName: s.stationName,
            // 경계 정류장은 위치가 애매하므로 전면통제여도 경고만 한다
            notice: s.boundary ? 'WARNING' : c.notice,
            grade: c.grade as 'CONFIRMED' | 'ESTIMATED',
            road: c.road,
            originalText: c.originalText,
            endsAt: c.endsAt.toISOString(),
            routes: s.routes ? s.routes.split(',').filter(Boolean) : [],
            noticeByRoute: s.boundary ? {} : noticeByRoute(c.operation),
            curbLane: isCurbLane(c.closure, c.originalText, s.boundary),
          }
          index.set(s.arsId, [...(index.get(s.arsId) ?? []), entry])
        }
      }
      return index
    })
  }

  /** 진행 중인 통제 목록 (앱의 안내·확인용) */
  async listActive(now = new Date()) {
    const controls = await this.prisma.trafficControl.findMany({
      where: { grade: { in: ['CONFIRMED', 'ESTIMATED'] }, clearedAt: null, startsAt: { lte: now }, endsAt: { gte: now } },
      include: { stops: true },
      orderBy: { endsAt: 'asc' },
    })
    return controls.filter((c) => inSchedule(c.schedule, now)).map((c) => ({
      road: c.road,
      startName: c.startName,
      endName: c.endName,
      pointName: c.pointName,
      direction: c.direction,
      closure: c.closure,
      grade: c.grade,
      notice: c.notice,
      originalText: c.originalText,
      timeText: c.timeText,
      operation: c.operation,
      startsAt: c.startsAt.toISOString(),
      endsAt: c.endsAt.toISOString(),
      stops: c.stops.map((s) => ({ arsId: s.arsId, stationName: s.stationName, boundary: s.boundary, routes: s.routes })),
    }))
  }

  /** 통제 조회가 실패해도 길찾기는 그대로 돌려준다 (판정만 빠지고 원인은 서버 로그에) */
  async annotate(plans: RoutePlan[]): Promise<RoutePlan[]> {
    let active: Map<string, ActiveControlStop[]>
    try {
      active = await this.getActiveStops()
    } catch (e) {
      console.error(`통제 정보 조회 실패, 판정 없이 길찾기만 응답: ${(e as Error).message}`)
      return plans
    }
    return annotatePlans(plans, active)
  }
}

const LEVEL_ORDER: Record<PlanControl['level'], number> = { NORMAL: 0, WARNING: 1, DETOUR: 2 }

/**
 * 경로 후보마다 버스 구간의 타는 곳·내리는 곳·지나는 곳을 영향 정류장과 대조해 판정을 붙이고,
 * 영향 없는 후보를 앞으로 정렬한다 (같은 판정끼리는 원래 순서 유지). 원본 후보(캐시)는 바꾸지 않는다.
 */
export function annotatePlans(plans: RoutePlan[], active: Map<string, ActiveControlStop[]>): RoutePlan[] {
  const annotated = plans.map((plan, index) => {
    const hits: ControlHit[] = []
    for (const leg of plan.legs) {
      if (leg.type !== 'BUS') continue
      const ids = stopIds(leg)
      ids.forEach((arsId, k) => {
        if (!arsId) return
        for (const c of active.get(arsId) ?? []) {
          // 이 구간에서 탈 버스 중 통제 구간을 지나는 노선만 (노선 정보가 없는 예전 결과는 정류장만으로 판정)
          const buses = c.routes.length ? leg.busNos.filter((no) => c.routes.includes(no)) : leg.busNos
          if (!buses.length) continue
          // 운행 확인 결과가 있는 노선은 그 결과를, 없는 노선은 통제 종류 기본값을. 하나라도 우회면 우회 추천
          const notice = buses.some((no) => (c.noticeByRoute[no] ?? c.notice) === 'DETOUR') ? 'DETOUR' : 'WARNING'
          const role = k === 0 ? 'BOARD' : k === ids.length - 1 ? 'ALIGHT' : 'PASS'
          hits.push({
            arsId,
            stationName: c.stationName,
            role,
            busNos: buses,
            notice,
            grade: c.grade,
            road: c.road,
            originalText: c.originalText,
            endsAt: c.endsAt,
            // 타고 내리는 정류장에서만 의미가 있다 (지나가기만 하는 정류장은 승객에게 영향 없음)
            curbLane: c.curbLane && notice === 'WARNING' && role !== 'PASS',
          })
        }
      })
    }
    const level: PlanControl['level'] = hits.some((h) => h.notice === 'DETOUR')
      ? 'DETOUR'
      : hits.length
        ? 'WARNING'
        : 'NORMAL'
    return { plan: { ...plan, control: { level, hits } }, index }
  })
  return annotated
    .sort((a, b) => LEVEL_ORDER[a.plan.control.level] - LEVEL_ORDER[b.plan.control.level] || a.index - b.index)
    .map((a) => a.plan)
}

/** 타는 곳 ~ 내리는 곳 정류장 번호. 지나는 정류장 번호가 없으면 타는 곳·내리는 곳만이라도 본다 */
function stopIds(leg: BusLeg): (string | null)[] {
  const ids = [...(leg.stopArsIds ?? [])]
  if (!ids.length) return [leg.startArsId, leg.endArsId]
  ids[0] = ids[0] ?? leg.startArsId
  ids[ids.length - 1] = ids[ids.length - 1] ?? leg.endArsId
  return ids
}
