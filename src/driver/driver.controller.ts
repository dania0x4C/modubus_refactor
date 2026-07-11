import {
  Body,
  Controller,
  Get,
  ParseIntPipe,
  Post,
  Query,
} from '@nestjs/common'
import { DriverService } from './driver.service'

@Controller('driver')
export class DriverController {
  constructor(private readonly driverService: DriverService) {}

  // code 입력 시 회사이름, id, 도시코드 반환
  @Post('code')
  async findBusCompanyIdAndCityCode(@Body('code') code: string) {
    return this.driverService.findBusCompanyIdAndCityCode(code)
  }

  @Post('bus-search')
  async findBusInfoByCompanyIdAndVehiclenoOrRoutnm(
    @Body('busCompanyId') busCompanyId: number,
    @Body('vehicleno') vehicleno?: string,
    @Body('routnm') routnm?: string,
  ) {
    return this.driverService.findBusInfoByCompanyIdAndVehiclenoOrRoutnm(
      busCompanyId,
      vehicleno,
      routnm,
    )
  }

  // 버스 아이디 반환 (운행 가능 여부 확인)
  @Post('busId')
  async confirmOperation(
    @Body('busCompanyId') busCompanyId: number,
    @Body('vehicleno') vehicleno: string,
  ) {
    return this.driverService.confirmOperation(busCompanyId, vehicleno)
  }

  @Post('station-list')
  async findRouteByBusIdAndCityCode(
    @Body('busId') busId: number,
    @Body('cityCode') cityCode: string,
  ) {
    return this.driverService.findRouteByBusIdAndCityCode(busId, cityCode)
  }

  // 버스 운행 상태 토글 (운행 시작/종료)
  @Post('bus-operation')
  async changeOperation(
    @Body('busId') busId: number,
    @Body('vehicleno') vehicleno: string,
  ) {
    const bus = await this.driverService.changeOperation(busId, vehicleno)
    return {
      message: 'Operation changed successfully',
      operation: bus.operation,
    }
  }

  // 롱폴링: 버스 위치 또는 탑승자 정보가 바뀌거나 타임아웃될 때까지 대기 후 최신 정보를 반환
  @Get('bus-info')
  async getBusInfo(@Query('busId', ParseIntPipe) busId: number) {
    return this.driverService.waitForBusUpdate(busId)
  }
}
