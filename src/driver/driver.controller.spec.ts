import { Test, TestingModule } from '@nestjs/testing'
import { DriverController } from './driver.controller'

describe('DriverController', () => {
  let controller: DriverController

  beforeEach(async () => {
    const module: TestingModule = await Test.createTestingModule({
      controllers: [DriverController],
    })
      // 의존성(Prisma·JWT·외부 API 서비스)은 빈 대역으로 채운다. 실제 동작은 test/ e2e에서 검증
      .useMocker(() => ({}))
      .compile()

    controller = module.get<DriverController>(DriverController)
  })

  it('should be defined', () => {
    expect(controller).toBeDefined()
  })
})
