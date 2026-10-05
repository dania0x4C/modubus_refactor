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
      for (const c of controls) {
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
    return controls.map((c) => ({
      road: c.road,
      startName: c.startName,
      endName: c.endName,
      pointName: c.pointName,
      direction: c.direction,
      closure: c.closure,
      grade: c.grade,
      notice: c.notice,
      originalText: c.originalText,
      startsAt: c.startsAt.toISOString(),
      endsAt: c.endsAt.toISOString(),
      stops: c.stops.map((s) => ({ arsId: s.arsId, stationName: s.stationName, boundary: s.boundary })),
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
          hits.push({
            arsId,
            stationName: c.stationName,
            role: k === 0 ? 'BOARD' : k === ids.length - 1 ? 'ALIGHT' : 'PASS',
            busNos: leg.busNos,
            notice: c.notice,
            grade: c.grade,
            road: c.road,
            originalText: c.originalText,
            endsAt: c.endsAt,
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
