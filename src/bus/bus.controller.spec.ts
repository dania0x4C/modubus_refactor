import { Test, TestingModule } from '@nestjs/testing'
import { BusController } from './bus.controller'

describe('BusController', () => {
  let controller: BusController

  beforeEach(async () => {
    const module: TestingModule = await Test.createTestingModule({
      controllers: [BusController],
    })
      // 의존성(Prisma·JWT·외부 API 서비스)은 빈 대역으로 채운다. 실제 동작은 test/ e2e에서 검증
      .useMocker(() => ({}))
      .compile()

    controller = module.get<BusController>(BusController)
  })

  it('should be defined', () => {
    expect(controller).toBeDefined()
  })
})
