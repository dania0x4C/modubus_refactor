import { BusService } from './bus.service'
import {
  Body,
  Controller,
  Delete,
  Get,
  Post,
  Query,
  Req,
  UseGuards,
} from '@nestjs/common'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { RequestWithUser } from 'src/lib/class/request-with-user.class'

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
