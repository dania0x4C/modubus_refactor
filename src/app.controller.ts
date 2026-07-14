import { Controller, Get, Post } from '@nestjs/common'
import { AppService } from './app.service'
import { externalApiCallCounter } from './lib/util/api-call-counter'

@Controller()
export class AppController {
  constructor(private readonly appService: AppService) {}

  @Get()
  getHello(): string {
    return this.appService.getHello()
  }

  // 외부 오픈 API 실제 호출 횟수 조회 (최적화 전/후 비교용)
  @Get('metrics')
  getMetrics() {
    return {
      total: externalApiCallCounter.total(),
      byEndpoint: externalApiCallCounter.snapshot(),
    }
  }

  // 호출 카운터 초기화 (비교 측정 구간을 나눌 때 사용)
  @Post('metrics/reset')
  resetMetrics() {
    externalApiCallCounter.reset()
    return { message: 'Metrics reset.' }
  }
}
