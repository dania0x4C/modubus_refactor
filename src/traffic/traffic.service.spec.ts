import { annotatePlans, ActiveControlStop, inSchedule, isCurbLane } from './traffic.service'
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
const control = (arsId: string, notice: 'DETOUR' | 'WARNING', extra: Partial<ActiveControlStop> = {}): [string, ActiveControlStop[]] => [
  arsId,
  [{ arsId, stationName: `통제${arsId}`, notice, grade: 'CONFIRMED', road: '청계천로', originalText: '청계천로 차 없는 거리', endsAt: '2026-10-10T13:00:00.000Z', routes: [], noticeByRoute: {}, curbLane: false, ...extra }],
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

describe('노선별 판정', () => {
  it('통제 구간을 지나지 않는 노선만 타는 구간은 경고하지 않는다 (경계 정류장)', () => {
    const active = new Map([control('01002', 'WARNING', { routes: ['472'] })])
    const [p] = annotatePlans([plan(bus('342', ['01001', '01002', '01003']))], active)
    expect(p.control?.level).toBe('NORMAL')
  })

  it('같은 구간을 가는 버스 중 통제 구간을 지나는 노선만 알려 준다', () => {
    const active = new Map([control('01002', 'DETOUR', { routes: ['472'] })])
    const leg = { ...bus('472', ['01001', '01002', '01003']), busNos: ['342', '472'] }
    const [p] = annotatePlans([plan(leg)], active)
    expect(p.control).toMatchObject({ level: 'DETOUR', hits: [{ busNos: ['472'] }] })
  })

  it('운행 확인에서 통과한 노선은 전면통제여도 경고만, 확인 안 된 노선이 있으면 우회 추천', () => {
    const active = new Map([control('01002', 'DETOUR', { routes: ['472', '342'], noticeByRoute: { '472': 'WARNING' } })])
    const only472 = annotatePlans([plan(bus('472', ['01001', '01002']))], active)[0]
    expect(only472.control?.level).toBe('WARNING')
    const both = annotatePlans([plan({ ...bus('472', ['01001', '01002']), busNos: ['472', '342'] })], active)[0]
    expect(both.control?.level).toBe('DETOUR')
  })
})

describe('정류장 쪽(하위) 차로 통제', () => {
  it('차로 통제 + 원문의 하위 차로 + 구간 위 정류장일 때만', () => {
    expect(isCurbLane('차로', '소공로 서울광장~한국은행앞/양방향 하위1개차로 통제', false)).toBe(true)
    expect(isCurbLane('차로', '녹사평대로 (용산구청 → 녹사평역) 지하차도 옆  하위차로 시설물보수', false)).toBe(true)
    expect(isCurbLane('차로', '동일로 (A → B) 2차로 시설물보수', false)).toBe(false) // 몇 번째 차로인지 모름
    expect(isCurbLane('차로', '소공로 하위1개차로 통제', true)).toBe(false) // 경계 정류장
    expect(isCurbLane('전면', '하위 2개차로', false)).toBe(false) // 전면통제는 우회 추천이 따로 있음
  })

  it('타는 곳·내리는 곳에서만 승하차 주의, 지나는 곳은 아님', () => {
    const active = new Map([control('01001', 'WARNING', { curbLane: true }), control('01002', 'WARNING', { curbLane: true })])
    const [p] = annotatePlans([plan(bus('A', ['01001', '01002', '01003']))], active)
    expect(p.control?.hits.map((h) => [h.role, h.curbLane])).toEqual([['BOARD', true], ['PASS', false]])
  })
})

describe('요일·시간대', () => {
  const sch = { slots: [{ days: ['월', '화', '수', '목', '금'], start: '11:00', end: '14:00' }, { days: ['토'], start: '14:00', end: '24:00' }] }
  // 2026-10-06(화) KST 12:00 = 03:00 UTC
  it('평일 시간대 안이면 진행 중, 밖이면 아님', () => {
    expect(inSchedule(sch, new Date('2026-10-06T03:00:00Z'))).toBe(true)
    expect(inSchedule(sch, new Date('2026-10-06T08:10:00Z'))).toBe(false) // KST 17:10
  })
  it('KST 기준 요일로 본다 (UTC로는 금요일 밤 = KST 토요일 아침이면 토요일 규칙)', () => {
    expect(inSchedule(sch, new Date('2026-10-10T06:00:00Z'))).toBe(true) // KST 토 15:00
    expect(inSchedule(sch, new Date('2026-10-09T23:00:00Z'))).toBe(false) // KST 토 08:00
  })
  it('일정이 없으면 기간 전체가 통제', () => {
    expect(inSchedule(null, new Date())).toBe(true)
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
