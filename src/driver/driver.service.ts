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
const BUS_UPDATED_EVENT = 'bus-updated'

interface BusRuntimeState {
  vehicleno: string
  routnm: string
  cityCode: string
  stops: RouteDetail[]
  station: StationInfo
  passengers: Passenger[]
}

@Injectable()
export class DriverService {
  private readonly runtimeStateByBusId = new Map<number, BusRuntimeState>()
  private readonly emitterByBusId = new Map<number, EventEmitter>()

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
   */
  async waitForBusUpdate(busId: number): Promise<BoardingInfo> {
    await this.getRuntimeState(busId)

    await longPoll<string>({
      emitter: this.getEmitter(busId),
      event: BUS_UPDATED_EVENT,
      timeoutMs: LONG_POLL_TIMEOUT_MS,
      pollIntervalMs: LOCATION_POLL_INTERVAL_MS,
      initial: this.buildStateSignature(busId),
      fetchSnapshot: async () => {
        await this.refreshBusLocation(busId).catch(() => undefined)
        return this.buildStateSignature(busId)
      },
      hasChanged: (previous, current) => previous !== current,
    })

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

  /** 외부 API에서 버스의 현재 위치를 가져와 정류장 상태를 갱신한다. */
  private async refreshBusLocation(busId: number): Promise<void> {
    const state = await this.getRuntimeState(busId)

    const locations = await this.nodeApiService.getBusesLocationByRouteno(
      state.routnm,
      state.vehicleno,
    )
    const location = locations?.[0]
    if (!location) return

    const nextStation: StationInfo = {
      currentStationId: location.stId,
      futureStationId: this.getNextStationId(location.stId, state.stops),
    }
    const arrivedAtNewStation =
      nextStation.currentStationId !== state.station.currentStationId

    state.station = nextStation

    if (arrivedAtNewStation) {
      await this.completeArrivedBoardings(busId, nextStation.currentStationId)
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

  private getNextStationId(
    currentStationId: string,
    stops: RouteDetail[],
  ): string | null {
    const currentIndex = stops.findIndex(
      (stop) => stop.stationId === currentStationId,
    )

    if (currentIndex === -1 || currentIndex === stops.length - 1) {
      return null // 경로에서 찾을 수 없거나 마지막 정류장인 경우
    }

    return stops[currentIndex + 1].stationId ?? null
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
