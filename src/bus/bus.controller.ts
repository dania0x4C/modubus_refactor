import { BusService } from './bus.service'
import {
  Body,
  Controller,
  Delete,
  Get,
  ParseFloatPipe,
  Post,
  Query,
  Req,
  UseGuards,
} from '@nestjs/common'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { RequestWithUser } from 'src/lib/class/request-with-user.class'
import { isSeoulBusApiMock } from 'src/api/bus-stop-api/bus-stop-api.service'
import { isRouteApiMock } from 'src/route/route.service'

@UseGuards(JwtAuthGuard)
@Controller('bus')
export class BusController {
  constructor(private readonly busService: BusService) {}

  @Get('/station/des-route')
  async getBusStationEnd(
    @Query('startStation') startStation: string,
    @Query('endStation') endStation: string,
  ) {
    return this.busService.findBusDestinationRoute(startStation, endStation)
  }

  @Get('/station')
  async getBusInfoToUser(
    @Query('routeno') routeno: string,
    @Query('startStation') startStation: string,
  ) {
    return this.busService.getBusInfoToUser(routeno, startStation)
  }

  // 앱용: 서버가 테스트 데이터 모드인지 (테스트 모드면 앱은 실제 GPS 대신 고정 테스트 위치를 쓴다)
  @Get('/mode')
  getMode() {
    return { isMock: isSeoulBusApiMock(), routeMock: isRouteApiMock() }
  }

  // 앱용: 내 위치 근처 서울 버스 정류장
  @Get('/nearby-stations')
  async getNearbyStations(
    @Query('latitude', ParseFloatPipe) latitude: number,
    @Query('longitude', ParseFloatPipe) longitude: number,
  ) {
    return this.busService.getNearbyStations(latitude, longitude)
  }

  // 앱용: 정류장 이름 검색
  @Get('/stations')
  async searchStations(@Query('q') q: string) {
    return this.busService.searchStations(q)
  }

  // 앱용: 정류장(arsId)에 도착 예정인 버스 목록
  @Get('/arrivals')
  async getStationArrivals(@Query('arsId') arsId: string) {
    return this.busService.getStationArrivals(arsId)
  }

  // 앱용: 도착 정보에서 고른 버스에 탑승 중임을 등록 (동일 버스 도움 요청 매칭용)
  @Post('/ride')
  async registerRide(
    @Req() req: RequestWithUser,
    @Body('vehicleno') vehicleno: string,
    @Body('routnm') routnm: string,
    @Body('stationName') stationName: string,
  ) {
    return this.busService.registerRide(
      req.user.userId,
      vehicleno,
      routnm,
      stationName,
    )
  }

  // 현재 내가 예약(또는 탑승 확정)한 버스 정보를 조회
  @Get('/my-boarding')
  async getMyBoarding(@Req() req: RequestWithUser) {
    return this.busService.getMyBoarding(req.user.userId)
  }

  @Post('/station')
  async reserveBus(
    @Req() req: RequestWithUser,
    @Body('startStation') startStation: string,
    @Body('endStation') endStation: string,
    @Body('vehicleno') vehicleno: string,
  ) {
    return this.busService.reserveBus(
      startStation,
      endStation,
      vehicleno,
      req.user.userId,
    )
  }

  @Delete('/station')
  async cancelBus(@Req() req: RequestWithUser) {
    return this.busService.cancelBus(req.user.userId)
  }

  // BLE 탑승확인: 승객 앱이 정류장 반경 진입 후 BLE로 예약한 버스의 비콘을 감지했을 때 호출
  @Post('/board-confirm')
  async confirmBoarding(
    @Req() req: RequestWithUser,
    @Body('vehicleno') vehicleno: string,
  ) {
    return this.busService.confirmBoarding(req.user.userId, vehicleno)
  }
}
