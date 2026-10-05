import { annotatePlans, ActiveControlStop } from './traffic.service'
import { RoutePlan } from 'src/route/Dto/route-plan'

const bus = (busNo: string, stops: (string | null)[]) => ({
  type: 'BUS' as const,
  busNos: [busNo],
  startName: 's',
  startArsId: stops[0],
  startLatitude: 0,
  startLongitude: 0,
  endName: 'e',
  endArsId: stops[stops.length - 1],
  stationCount: stops.length - 1,
  minutes: 10,
  stops: stops.map((_, i) => `정류장${i}`),
  stopArsIds: stops,
})
const plan = (...legs: ReturnType<typeof bus>[]): RoutePlan => ({ totalMinutes: 20, transferCount: legs.length - 1, walkMinutes: 0, fare: 1500, legs })
const control = (arsId: string, notice: 'DETOUR' | 'WARNING'): [string, ActiveControlStop[]] => [
  arsId,
  [{ arsId, stationName: `통제${arsId}`, notice, grade: 'CONFIRMED', road: '청계천로', originalText: '청계천로 차 없는 거리', endsAt: '2026-10-10T13:00:00.000Z' }],
]

describe('길찾기 × 통제 판정', () => {
  const plans = [
    plan(bus('A', ['01001', '01002', '01003'])), // 지나는 곳이 전면통제 정류장
    plan(bus('B', ['01001', '09999'])), // 영향 없음
    plan(bus('C', ['01005', '01006'])), // 타는 곳이 차로 통제 정류장
  ]
  const active = new Map([control('01002', 'DETOUR'), control('01005', 'WARNING')])

  it('영향 없음 → 경고 → 우회 추천 순으로 정렬하고, 만난 정류장과 역할(타는 곳·지나는 곳)을 알려 준다', () => {
    const out = annotatePlans(plans, active)
    expect(out.map((p) => (p.legs[0] as any).busNos[0])).toEqual(['B', 'C', 'A'])
    expect(out.map((p) => p.control?.level)).toEqual(['NORMAL', 'WARNING', 'DETOUR'])
    expect(out[2].control?.hits[0]).toMatchObject({ arsId: '01002', role: 'PASS', busNos: ['A'], notice: 'DETOUR' })
    expect(out[1].control?.hits[0]).toMatchObject({ arsId: '01005', role: 'BOARD', notice: 'WARNING' })
  })

  it('원본 경로(캐시된 객체)는 바꾸지 않는다', () => {
    annotatePlans(plans, active)
    expect(plans.every((p) => p.control === undefined)).toBe(true)
  })

  it('지나는 정류장 번호가 없으면 타는 곳·내리는 곳 번호로라도 대조한다', () => {
    const noIds = { ...bus('D', ['01007', '01002']), stopArsIds: [] }
    const [p] = annotatePlans([plan(noIds as any)], active)
    expect(p.control).toMatchObject({ level: 'DETOUR', hits: [{ role: 'ALIGHT' }] })
  })

  it('진행 중인 통제가 없으면 모두 정상, 순서 그대로', () => {
    const out = annotatePlans(plans, new Map())
    expect(out.map((p) => (p.legs[0] as any).busNos[0])).toEqual(['A', 'B', 'C'])
    expect(out.every((p) => p.control?.level === 'NORMAL')).toBe(true)
  })
})

describe('통제 조회 실패', () => {
  it('DB 오류여도 길찾기 결과는 그대로 돌려준다 (판정만 빠짐)', async () => {
    const { TrafficService } = await import('./traffic.service')
    const broken = { trafficControl: { findMany: async () => { throw new Error('table does not exist') } } }
    const service = new TrafficService(broken as any)
    const plans = [plan(bus('A', ['01001', '01002']))]
    const spy = jest.spyOn(console, 'error').mockImplementation(() => undefined)
    await expect(service.annotate(plans)).resolves.toBe(plans)
    expect(spy).toHaveBeenCalled()
    spy.mockRestore()
  })
})
