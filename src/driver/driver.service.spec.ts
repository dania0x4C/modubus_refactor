import { Test, TestingModule } from '@nestjs/testing'
import { DriverService } from './driver.service'

describe('DriverService', () => {
  let service: DriverService

  beforeEach(async () => {
    const module: TestingModule = await Test.createTestingModule({
      providers: [DriverService],
    })
      // 의존성(Prisma·JWT·외부 API 서비스)은 빈 대역으로 채운다. 실제 동작은 test/ e2e에서 검증
      .useMocker(() => ({}))
      .compile()

    service = module.get<DriverService>(DriverService)
  })

  it('should be defined', () => {
    expect(service).toBeDefined()
  })
})
