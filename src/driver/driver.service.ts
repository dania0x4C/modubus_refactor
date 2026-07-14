import {
  Injectable,
  ConflictException,
  NotFoundException,
} from '@nestjs/common'
import { EventEmitter } from 'events'
import { Bus, PrismaClient } from '@prisma/client'
import { Passenger } from './Dto/passengers'
import {
  BoardingInfo,
  StationInfo,
  UpcomingStationSummary,
} from './Dto/boardingInfo'
import { BusCompanyInfo } from './Dto/busCompanyInfo'
import { BusInfo } from './Dto/busInfo'
import { OperationConfirmation } from './Dto/operationConfirmation'
import { NodeApiService } from 'src/api/node-api/node-api.service'
import { Route, RouteDetail } from 'src/api/node-api/Dto/route'
import { longPoll } from 'src/lib/util/long-poll'

const LONG_POLL_TIMEOUT_MS = 25_000
const LOCATION_POLL_INTERVAL_MS = 4_000
const MAX_LOCATION_POLL_INTERVAL_MS = 30_000 // 연속 실패 시 백오프 상한
const BUS_UPDATED_EVENT = 'bus-updated'

interface BusRuntimeState {
  vehicleno: string
  routnm: string
  cityCode: string
  stops: RouteDetail[]
  station: StationInfo
  passengers: Passenger[]
}

interface RoutePollerState {
  subscriberCount: number
  consecutiveFailures: number
  timer: NodeJS.Timeout | null
}

@Injectable()
export class DriverService {
  private readonly runtimeStateByBusId = new Map<number, BusRuntimeState>()
  private readonly emitterByBusId = new Map<number, EventEmitter>()
  /** 같은 노선을 보는 여러 롱폴링 요청이 외부 위치조회를 공유하기 위한 노선 단위 백그라운드 폴러 */
  private readonly routePollers = new Map<string, RoutePollerState>()

  constructor(
    private readonly prisma: PrismaClient,
    private readonly nodeApiService: NodeApiService,
  ) {}

  // 1. 버스회사 코드 입력 -> 회사id와 도시코드를 반환
  async findBusCompanyIdAndCityCode(code: string): Promise<BusCompanyInfo> {
    const busCompany = await this.prisma.busCompany.findFirst({
      where: { code },
      select: { name: true, id: true, cityCode: true },
    })

    if (!busCompany) {
      throw new NotFoundException('No company found with provided code')
    }

    return busCompany
  }

  // 2. 버스회사 아이디 and (버스 차량번호 or 노선번호)를 통해 관련있는 모든 버스 반환
  async findBusInfoByCompanyIdAndVehiclenoOrRoutnm(
    busCompanyId: number,
    vehicleno?: string,
    routnm?: string,
  ): Promise<BusInfo[]> {
    const buses = await this.prisma.bus.findMany({
      where: {
        busCompanyId,
        OR: [{ vehicleno }, { routnm }],
      },
      include: {
        busCompany: { select: { cityCode: true } },
      },
    })

    if (buses.length === 0) {
      throw new NotFoundException('No bus found with the provided criteria')
    }

    return buses.map((bus) => ({
      vehicleno: bus.vehicleno,
      routnm: bus.routnm,
      cityCode: bus.busCompany.cityCode,
    }))
  }

  // 3. 회사 아이디, 차량번호 입력 -> 운행상태확인 -> 버스의 id 반환
  async confirmOperation(
    busCompanyId: number,
    vehicleno: string,
  ): Promise<OperationConfirmation> {
    const bus = await this.prisma.bus.findFirst({
      where: { busCompanyId, vehicleno },
      select: { operation: true, id: true },
    })

    if (!bus) {
      throw new NotFoundException('Bus not found')
    }

    if (bus.operation) {
      throw new ConflictException(
        'The bus is currently operating, please select another bus',
      )
    }

    return { busId: bus.id }
  }

  // 4. 버스 id -> 노선번호 -> 노선 아이디 -> 노선 경로
  async findRouteByBusIdAndCityCode(
    busId: number,
    cityCode: string,
  ): Promise<Route> {
    const bus = await this.prisma.bus.findFirst({
      where: { id: busId },
      select: { routnm: true },
    })

    if (!bus) {
      throw new NotFoundException('Bus not found')
    }

    return this.nodeApiService.getRouteDetails(bus.routnm, cityCode)
  }

  // 버스 운행 상태 변경. 운행 종료 시 해당 버스의 실시간 캐시를 정리한다.
  async changeOperation(busId: number, vehicleno: string): Promise<Bus> {
    const bus = await this.prisma.bus.findFirst({
      where: { id: busId, vehicleno },
    })

    if (!bus) {
      throw new NotFoundException(
        `Bus with vehicle number ${vehicleno} not found`,
      )
    }

    const updatedBus = await this.prisma.bus.update({
      where: { id: bus.id },
      data: { operation: !bus.operation },
    })

    if (!updatedBus.operation) {
      // 운행 종료: 이 버스에 남아있던 예약/탑승 기록을 정리해 승객이 새로 예약할 수 있게 한다
      await this.prisma.boarding.deleteMany({ where: { busId } })
      this.clearRuntimeState(busId)
    }

    return updatedBus
  }

  /**
   * 롱폴링: 버스 위치 또는 탑승자 정보가 바뀔 때까지(최대 LONG_POLL_TIMEOUT_MS) 대기 후
   * 최신 정보를 반환한다. 변화가 없어도 타임아웃되면 현재 상태를 그대로 반환해
   * 클라이언트가 즉시 재요청할 수 있게 한다.
   *
   * 실제 위치 조회는 이 메서드가 아니라 노선 단위 공유 폴러(subscribeRoutePoller)가 담당하므로,
   * 같은 노선을 여러 요청이 동시에 보고 있어도 외부 API 호출은 노선당 하나로 공유된다.
   */
  async waitForBusUpdate(busId: number): Promise<BoardingInfo> {
    const state = await this.getRuntimeState(busId)
    const routeKey = this.routeKeyFor(state)

    this.subscribeRoutePoller(routeKey, state.routnm)
    try {
      await longPoll<string>({
        emitter: this.getEmitter(busId),
        event: BUS_UPDATED_EVENT,
        timeoutMs: LONG_POLL_TIMEOUT_MS,
        pollIntervalMs: LOCATION_POLL_INTERVAL_MS,
        initial: this.buildStateSignature(busId),
        fetchSnapshot: async () => this.buildStateSignature(busId),
        hasChanged: (previous, current) => previous !== current,
      })
    } finally {
      this.unsubscribeRoutePoller(routeKey)
    }

    return this.buildBoardingInfo(busId)
  }

  /** 승객이 예약/취소/탑승확인 되었을 때 호출되어 캐시를 갱신하고 대기 중인 롱폴링을 즉시 깨운다. */
  async notifyBusPassengersChanged(busId: number): Promise<void> {
    const state = this.runtimeStateByBusId.get(busId)
    if (!state) return // 아직 아무도 이 버스의 정보를 조회한 적이 없으면 캐시할 필요가 없다

    state.passengers = await this.loadPassengers(busId)
    this.getEmitter(busId).emit(BUS_UPDATED_EVENT)
  }

  private async getRuntimeState(busId: number): Promise<BusRuntimeState> {
    const existing = this.runtimeStateByBusId.get(busId)
    if (existing) return existing

    const bus = await this.prisma.bus.findUnique({
      where: { id: busId },
      include: { busCompany: { select: { cityCode: true } } },
    })

    if (!bus) {
      throw new NotFoundException('Bus information is currently unavailable')
    }

    const route = await this.nodeApiService.getRouteDetails(
      bus.routnm,
      bus.busCompany.cityCode,
    )

    const state: BusRuntimeState = {
      vehicleno: bus.vehicleno,
      routnm: bus.routnm,
      cityCode: bus.busCompany.cityCode,
      stops: route.stops,
      station: {
        currentStationId: route.stops[0]?.stationId ?? null,
        futureStationId: route.stops[1]?.stationId ?? null,
      },
      passengers: await this.loadPassengers(busId),
    }

    this.runtimeStateByBusId.set(busId, state)
    return state
  }

  private getEmitter(busId: number): EventEmitter {
    const existing = this.emitterByBusId.get(busId)
    if (existing) return existing

    const emitter = new EventEmitter()
    emitter.setMaxListeners(0)
    this.emitterByBusId.set(busId, emitter)
    return emitter
  }

  private clearRuntimeState(busId: number): void {
    this.runtimeStateByBusId.delete(busId)
    this.emitterByBusId.delete(busId)
  }

  private routeKeyFor(state: BusRuntimeState): string {
    return `${state.cityCode}:${state.routnm}`
  }

  /** 노선 폴러 구독 시작. 이미 돌고 있으면 구독자 수만 늘리고, 없으면 새로 시작한다. */
  private subscribeRoutePoller(routeKey: string, routnm: string): void {
    let poller = this.routePollers.get(routeKey)
    if (!poller) {
      poller = { subscriberCount: 0, consecutiveFailures: 0, timer: null }
      this.routePollers.set(routeKey, poller)
    }
    poller.subscriberCount += 1

    if (!poller.timer) {
      this.scheduleRoutePollTick(routeKey, routnm, 0)
    }
  }

  /** 구독 해제. 이 노선을 보는 요청이 더 이상 없으면 폴러를 완전히 멈춰 불필요한 호출을 막는다. */
  private unsubscribeRoutePoller(routeKey: string): void {
    const poller = this.routePollers.get(routeKey)
    if (!poller) return

    poller.subscriberCount = Math.max(0, poller.subscriberCount - 1)
    if (poller.subscriberCount === 0) {
      if (poller.timer) clearTimeout(poller.timer)
      this.routePollers.delete(routeKey)
    }
  }

  private scheduleRoutePollTick(
    routeKey: string,
    routnm: string,
    delayMs: number,
  ): void {
    const poller = this.routePollers.get(routeKey)
    if (!poller) return

    poller.timer = setTimeout(() => {
      void this.runRoutePollTick(routeKey, routnm)
    }, delayMs)
  }

  private async runRoutePollTick(
    routeKey: string,
    routnm: string,
  ): Promise<void> {
    const poller = this.routePollers.get(routeKey)
    if (!poller) return // 그 사이 구독자가 다 빠져 폴러가 정리된 경우

    try {
      await this.refreshRoutePositions(routeKey, routnm)
      poller.consecutiveFailures = 0
    } catch {
      poller.consecutiveFailures += 1
    }

    const stillSubscribed = this.routePollers.get(routeKey)
    if (!stillSubscribed || stillSubscribed.subscriberCount === 0) return

    this.scheduleRoutePollTick(
      routeKey,
      routnm,
      this.computePollInterval(stillSubscribed.consecutiveFailures),
    )
  }

  /** 연속 실패 시 폴링 주기를 지수적으로 늘려 장애/한도초과 중인 외부 API에 부담을 덜 준다. */
  private computePollInterval(consecutiveFailures: number): number {
    if (consecutiveFailures === 0) return LOCATION_POLL_INTERVAL_MS

    const backoff = LOCATION_POLL_INTERVAL_MS * 2 ** consecutiveFailures
    return Math.min(backoff, MAX_LOCATION_POLL_INTERVAL_MS)
  }

  /** 노선 전체 차량 위치를 한 번에 조회해, 이 노선을 운행 중인 모든 버스의 상태를 갱신한다. */
  private async refreshRoutePositions(
    routeKey: string,
    routnm: string,
  ): Promise<void> {
    const positions = await this.nodeApiService.getRouteVehiclePositions(routnm)
    const positionByVehicleno = new Map(
      positions.map((position) => [position.vehicleno, position]),
    )

    for (const [busId, state] of this.runtimeStateByBusId) {
      if (this.routeKeyFor(state) !== routeKey) continue

      const position = positionByVehicleno.get(state.vehicleno)
      if (!position) continue

      const nextStation: StationInfo = {
        currentStationId: position.currentStationId,
        futureStationId: position.futureStationId,
      }
      const changed =
        nextStation.currentStationId !== state.station.currentStationId ||
        nextStation.futureStationId !== state.station.futureStationId

      state.station = nextStation

      if (changed) {
        await this.completeArrivedBoardings(busId, nextStation.currentStationId)
        this.getEmitter(busId).emit(BUS_UPDATED_EVENT)
      }
    }
  }

  /** 하차 정류장에 도착한 탑승자의 탑승 기록을 정리(하차 완료 처리)한다. */
  private async completeArrivedBoardings(
    busId: number,
    stationId: string | null,
  ): Promise<void> {
    if (!stationId) return

    const arrivedBoardings = await this.prisma.boarding.findMany({
      where: { busId, boarded: true, endStation: stationId },
      select: { id: true },
    })
    if (arrivedBoardings.length === 0) return

    await this.prisma.boarding.deleteMany({
      where: { id: { in: arrivedBoardings.map((boarding) => boarding.id) } },
    })

    const state = this.runtimeStateByBusId.get(busId)
    if (state) {
      state.passengers = await this.loadPassengers(busId)
    }
  }

  /** DB에서 특정 버스의 전체 탑승자(예약 포함) 목록을 최신 상태로 가져온다. */
  private async loadPassengers(busId: number): Promise<Passenger[]> {
    const boardings = await this.prisma.boarding.findMany({
      where: { busId },
      include: {
        user: { include: { requires: true } },
      },
    })

    return boardings.map((boarding) => ({
      userId: boarding.userId,
      startStation: boarding.startStation,
      endStation: boarding.endStation,
      requires: boarding.user.requires.map((require) => require.require),
      boarded: boarding.boarded,
    }))
  }

  private buildStateSignature(busId: number): string {
    const state = this.runtimeStateByBusId.get(busId)
    if (!state) return ''

    return JSON.stringify({
      station: state.station,
      passengers: state.passengers.map(
        (passenger) => `${passenger.userId}:${passenger.boarded}`,
      ),
    })
  }

  private buildBoardingInfo(busId: number): BoardingInfo {
    const state = this.runtimeStateByBusId.get(busId)
    if (!state) {
      return {
        station: { currentStationId: null, futureStationId: null },
        passengers: [],
        upcomingPassengers: [],
      }
    }

    return {
      station: state.station,
      passengers: state.passengers,
      upcomingPassengers: this.buildUpcomingSummary(state),
    }
  }

  /** 현재 정류장 이후 정류장들에 대한 탑승/하차 예정 인원을 계산한다. */
  private buildUpcomingSummary(
    state: BusRuntimeState,
  ): UpcomingStationSummary[] {
    const currentIndex = state.stops.findIndex(
      (stop) => stop.stationId === state.station.currentStationId,
    )
    const upcomingStops = state.stops.slice(currentIndex + 1)

    return upcomingStops
      .filter((stop): stop is RouteDetail & { stationId: string } =>
        Boolean(stop.stationId),
      )
      .map((stop) => ({
        station: stop.nodenm,
        stationId: stop.stationId,
        boardingCount: state.passengers.filter(
          (passenger) =>
            !passenger.boarded && passenger.startStation === stop.stationId,
        ).length,
        alightingCount: state.passengers.filter(
          (passenger) =>
            passenger.boarded && passenger.endStation === stop.stationId,
        ).length,
      }))
  }
}
