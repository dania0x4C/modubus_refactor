import { Controller, Get, ParseFloatPipe, Query, UseGuards } from '@nestjs/common'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { RouteService } from './route.service'

@UseGuards(JwtAuthGuard)
@Controller('route')
export class RouteController {
  constructor(private readonly routeService: RouteService) {}

  // 목적지 검색 (서울 지역 장소)
  @Get('places')
  async searchPlaces(@Query('q') q: string) {
    return this.routeService.searchPlaces(q)
  }

  // 출발 → 도착 버스 경로 (버스↔버스 환승 포함)
  @Get('plans')
  async searchPlans(
    @Query('fromLat', ParseFloatPipe) fromLat: number,
    @Query('fromLng', ParseFloatPipe) fromLng: number,
    @Query('toLat', ParseFloatPipe) toLat: number,
    @Query('toLng', ParseFloatPipe) toLng: number,
    @Query('toName') toName?: string,
  ) {
    return this.routeService.searchPlans(
      { latitude: fromLat, longitude: fromLng },
      { latitude: toLat, longitude: toLng, name: toName },
    )
  }
}
