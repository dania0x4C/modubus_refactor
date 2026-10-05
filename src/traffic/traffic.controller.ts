import { Controller, Get, UseGuards } from '@nestjs/common'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { TrafficService } from './traffic.service'

@UseGuards(JwtAuthGuard)
@Controller('traffic')
export class TrafficController {
  constructor(private readonly trafficService: TrafficService) {}

  // 지금 진행 중인 통제 (확정·추정만, 미특정은 보이지 않음)
  @Get('active')
  async active() {
    return { controls: await this.trafficService.listActive() }
  }
}
