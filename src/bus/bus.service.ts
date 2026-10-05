import { Length } from 'class-validator'
import {
  BadRequestException,
  Injectable,
  NotFoundException,
} from '@nestjs/common'
import { LocationSearchApiService } from '../api/location-search-api/location-search-api.service'
import { Location } from './Dto/location'
import { BusStopApiService } from '../api/bus-stop-api/bus-stop-api.service'
import { OdsayApiService } from '../api/odsay-api/odsay-api.service'
import { NodeApiService } from 'src/api/node-api/node-api.service'
import { PrismaClient } from '@prisma/client'
import { DriverService } from 'src/driver/driver.service'
import { BusRouteInfo } from 'src/api/odsay-api/Dto/busRouteInfo'
import { BusArrivalInfo } from 'src/api/bus-stop-api/Dto/busArriveInfo'
import { MyBoardingInfo } from './Dto/myBoardingInfo'
import { isSeoulBusApiMock } from 'src/api/bus-stop-api/bus-stop-api.service'

// 앱에서 탑승 등록한 서울 버스 중 기사 앱에 등록되지 않은 차량을 묶어두는 회사
const UNREGISTERED_SEOUL_COMPANY = {
  code: 'SEOUL_UNREGISTERED',
  name: '서울(기사 미등록)',
  cityCode: '21', // 이 코드베이스에서 서울을 뜻하는 값 (node-api fetchRouteDetails 참고)
}

@Injectable()
export class BusService {
  constructor(
    private prisma: PrismaClient,
    private nodeApiService: NodeApiService,
    private locationSearchApiService: LocationSearchApiService,
    private busStopApiService: BusStopApiService,
    private odsayApiService: OdsayApiService,
    private driverService: DriverService,
  ) {}

  // 주어진 버스 정류장 위치에 대한 버스 도착 정보를 반환
  async busToStation(station: Location): Promise<BusArrivalInfo[]> {
    const stationInfos = await this.busStopApiService.busToStation(
      station.lat,
      station.lon,
    )

    if (!stationInfos) {
      throw new Error('Failed to fetch bus station information')
    }

    const stationInfo = stationInfos[0]
    const busArrivalInfo: BusArrivalInfo[] =
      await this.busStopApiService.busArrivalInfo(stationInfo.arsId)
    return busArrivalInfo
  }

  async findBusDestinationRoute(
    startStation: string,
    endStation: string,
  ): Promise<BusRouteInfo[]> {
    const startLocation = await this.locationSearchApiService.performSearch(
      startStation,
    )

    if (!startLocation) {
      throw new NotFoundException(
        'No station found for the given start location',
      )
    }

    const endLocation = await this.locationSearchApiService.performSearch(
      endStation,
    )

    if (!endLocation) {
      throw new NotFoundException('No station found for the given end location')
    }

    const startX = startLocation.lon
    const startY = startLocation.lat

    const endX = endLocation.lon
    const endY = endLocation.lat
    const busRouteData: BusRouteInfo[] =
      await this.odsayApiService.searchBusRoutes(startX, startY, endX, endY)

    return busRouteData
  }

  async getBusInfoToUser(routeno: string, startStation: string) {
    const nodeInfo = await this.locationSearchApiService.performSearch(
      startStation,
    )
    const stationInfo = await this.busStopApiService.busToStation(
      nodeInfo.lat,
      nodeInfo.lon,
    )

    let busInfo2 = null

    // stationInfo 배열에 있는 모든 정류장을 병렬로 확인
    await Promise.all(
      stationInfo.map(async (station) => {
        if (busInfo2) return // 이미 찾았으면 나머지 요청은 중단

        try {
          const busInfo = await this.busStopApiService.busArrivalInfo(
            station.arsId,
          )

          // busInfo가 null인지 확인
          if (!busInfo) {
            console.error(
              `Failed to fetch bus info for station: ${station.stationNm} (${station.arsId})`,
            )
            return
          }

          // 라우트 번호와 일치하는 버스를 필터링
          const matchingBus = busInfo.filter(
            (bus) =>
              bus.rtNm.trim().toLowerCase() === routeno.trim().toLowerCase(),
          )

          console.log('matchingBus', matchingBus)

          if (matchingBus.length > 0) {
            const ord = matchingBus[0].staOrd
            const routeId = matchingBus[0].busRouteId
            const stId = station.stationId

            busInfo2 = await this.busStopApiService.SeoulBoardBusInfo(
              parseInt(ord),
              stId,
              routeId,
            )
            console.log('busInfo2', busInfo2)
          }
        } catch (error) {
          console.error(`Error fetching bus arrival info: ${error.message}`)
        }
      }),
    )

    if (!busInfo2) {
      throw new Error('No matching bus found for the provided route number')
    }

    return busInfo2
  }

  async reserveBus(
    startStation: string,
    endStation: string,
    vehicleno: string,
    userId: number,
  ) {
    const bus = await this.prisma.bus.findUnique({
      where: { vehicleno: vehicleno },
      include: { busCompany: { select: { cityCode: true } } },
    })

    if (!bus) {
      throw new NotFoundException(`ID ${vehicleno} not found`)
    }

    const routeDetail = await this.nodeApiService.getRouteDetails(
      bus.routnm,
      bus.busCompany.cityCode,
    )
    const startStationInfo = routeDetail.stops.find(
      (stop) => stop.nodenm === startStation,
    )

    const endStationInfo = routeDetail.stops.find(
      (stop) => stop.nodenm === endStation,
    )

    if (!startStationInfo || !endStationInfo) {
      throw new NotFoundException(
        'Start or end station not found on the given bus route',
      )
    }

    await this.prisma.boarding.create({
      data: {
        busId: bus.id,
        userId: userId,
        startStation: startStationInfo.stationId,
        endStation: endStationInfo.stationId,
      },
    })

    await this.driverService.notifyBusPassengersChanged(bus.id)

    return { message: 'Boarding record changed.' }
  }

  async cancelBus(userId: number) {
    // Step 1: Boarding 테이블에서 해당 userId로 데이터를 찾음
    const cancelUser = await this.prisma.boarding.findFirst({
      where: { userId: userId },
    })

    // Step 2: 해당 유저의 boarding 기록이 없을 때 예외 처리
    if (!cancelUser) {
      throw new NotFoundException(
        `No boarding record found for user with ID ${userId}`,
      )
    }

    // Step 3: Boarding 테이블에서 해당 기록 삭제
    await this.prisma.boarding.delete({
      where: { id: cancelUser.id },
    })

    // Step 4: 해당 버스를 롱폴링 중인 기사에게 승객 정보 변경 알림
    await this.driverService.notifyBusPassengersChanged(cancelUser.busId)

    return { message: 'Boarding record changed.' }
  }

  /**
   * BLE 탑승확인: 예약된 버스의 BLE 비콘이 실제로 감지되었을 때 호출되어
   * 예약(reserveBus)과 별개로 물리적 탑승 여부를 확정한다.
   */
  async confirmBoarding(userId: number, vehicleno: string) {
    const boarding = await this.prisma.boarding.findFirst({
      where: { userId },
      include: { bus: true },
    })

    if (!boarding) {
      throw new NotFoundException('예약된 탑승 정보가 없습니다')
    }

    if (boarding.bus.vehicleno !== vehicleno) {
      throw new BadRequestException(
        '예약한 버스와 감지된 버스가 일치하지 않습니다',
      )
    }

    if (boarding.boarded) {
      return { message: 'Boarding already confirmed.' }
    }

    await this.prisma.boarding.update({
      where: { id: boarding.id },
      data: { boarded: true, boardedAt: new Date() },
    })

    await this.driverService.notifyBusPassengersChanged(boarding.busId)

    return { message: 'Boarding confirmed.' }
  }

  // 앱용: 좌표 근처 서울 버스 정류장
  async getNearbyStations(latitude: number, longitude: number) {
    const stations = await this.busStopApiService.getNearbyStations(
      latitude,
      longitude,
    )
    return { isMock: isSeoulBusApiMock(), stations }
  }

  // 앱용: 정류장 이름 검색 (2글자 이상)
  async searchStations(query: string) {
    const q = (query ?? '').trim()
    if (q.length < 2) {
      throw new BadRequestException('정류장 이름을 두 글자 이상 입력해 주세요')
    }
    const stations = await this.busStopApiService.searchStations(q)
    return { isMock: isSeoulBusApiMock(), stations: stations.slice(0, 20) }
  }

  // 앱용: 정류장 도착 예정 버스
  async getStationArrivals(arsId: string) {
    const arrivals = await this.busStopApiService.getStationArrivals(arsId)
    return { isMock: isSeoulBusApiMock(), arrivals }
  }

  /**
   * 앱용 탑승 등록: 도착 정보에서 고른 실제 서울 버스(차량번호)에 탑승 중임을 등록한다.
   * 기존 reserveBus는 기사 앱에 등록된 버스만 받기 때문에, 동일 버스 도움 요청 매칭을 위해
   * 미등록 차량은 Bus 행을 만들어 두고 Boarding을 새로 건다(기존 탑승 기록은 교체).
   */
  async registerRide(
    userId: number,
    vehicleno: string,
    routnm: string,
    stationName: string,
  ) {
    if (!vehicleno || !routnm || !stationName) {
      throw new BadRequestException('차량번호, 노선번호, 정류장 이름은 필수입니다')
    }

    const company = await this.prisma.busCompany.upsert({
      where: { code: UNREGISTERED_SEOUL_COMPANY.code },
      update: {},
      create: UNREGISTERED_SEOUL_COMPANY,
    })
    const bus = await this.prisma.bus.upsert({
      where: { vehicleno },
      update: {},
      create: { vehicleno, routnm, operation: false, busCompanyId: company.id },
    })

    const previous = await this.prisma.boarding.findUnique({ where: { userId } })
    if (previous) {
      await this.prisma.boarding.delete({ where: { id: previous.id } })
      await this.driverService.notifyBusPassengersChanged(previous.busId)
    }

    await this.prisma.boarding.create({
      data: {
        busId: bus.id,
        userId,
        startStation: stationName,
        endStation: '',
        boarded: true,
        boardedAt: new Date(),
      },
    })
    await this.driverService.notifyBusPassengersChanged(bus.id)

    return this.getMyBoarding(userId)
  }

  /** 내가 현재 예약(또는 탑승 확정)한 버스 정보를 조회한다. 예약이 없으면 null을 반환한다. */
  async getMyBoarding(userId: number): Promise<MyBoardingInfo | null> {
    const boarding = await this.prisma.boarding.findFirst({
      where: { userId },
      include: { bus: true },
    })

    if (!boarding) {
      return null
    }

    return {
      busId: boarding.busId,
      vehicleno: boarding.bus.vehicleno,
      routnm: boarding.bus.routnm,
      startStation: boarding.startStation,
      endStation: boarding.endStation,
      boarded: boarding.boarded,
      boardedAt: boarding.boardedAt,
    }
  }
}
