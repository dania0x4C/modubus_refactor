import { Test, TestingModule } from '@nestjs/testing'
import { AppController } from './app.controller'
import { AppService } from './app.service'
import { externalApiCallCounter } from './lib/util/api-call-counter'

describe('AppController', () => {
  let appController: AppController

  beforeEach(async () => {
    const app: TestingModule = await Test.createTestingModule({
      controllers: [AppController],
      providers: [AppService],
    }).compile()

    appController = app.get<AppController>(AppController)
    externalApiCallCounter.reset()
  })

  it('GET / 는 서비스 응답을 그대로 돌려준다 (서버 동작 확인용)', () => {
    expect(appController.getHello()).toBe(new AppService().getHello())
  })

  it('GET /metrics 는 외부 API 호출 수를 엔드포인트별로, POST /metrics/reset 은 0으로', () => {
    externalApiCallCounter.increment('getStationByPos')
    externalApiCallCounter.increment('getStationByPos')
    expect(appController.getMetrics()).toEqual({ total: 2, byEndpoint: { getStationByPos: 2 } })
    appController.resetMetrics()
    expect(appController.getMetrics()).toEqual({ total: 0, byEndpoint: {} })
  })
})
