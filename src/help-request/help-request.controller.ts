import {
  Body,
  Controller,
  Delete,
  Get,
  Param,
  ParseFloatPipe,
  ParseIntPipe,
  Post,
  Query,
  Req,
  UseGuards,
} from '@nestjs/common'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { RequestWithUser } from 'src/lib/class/request-with-user.class'
import { HelpRequestService } from './help-request.service'
import { CreateHelpRequestDto } from './Dto/create-help-request.dto'

@UseGuards(JwtAuthGuard)
@Controller('help-request')
export class HelpRequestController {
  constructor(private readonly helpRequestService: HelpRequestService) {}

  // 도움 요청 생성: "~번 버스 탈 거니까 도와주세요"를 주변에 브로드캐스트
  @Post()
  async createHelpRequest(
    @Req() req: RequestWithUser,
    @Body('routnm') routnm: string,
    @Body('stationName') stationName: string,
    @Body('latitude') latitude: number,
    @Body('longitude') longitude: number,
  ) {
    const dto: CreateHelpRequestDto = {
      routnm,
      stationName,
      latitude,
      longitude,
    }
    return this.helpRequestService.createHelpRequest(req.user.userId, dto)
  }

  @Delete()
  async cancelMyHelpRequest(@Req() req: RequestWithUser) {
    await this.helpRequestService.cancelMyHelpRequest(req.user.userId)
    return { message: 'Help request cancelled.' }
  }

  @Post(':id/accept')
  async acceptHelpRequest(
    @Req() req: RequestWithUser,
    @Param('id', ParseIntPipe) id: number,
  ) {
    return this.helpRequestService.acceptHelpRequest(req.user.userId, id)
  }

  // 롱폴링: 현재 위치(latitude, longitude) 반경 내의 대기 중인 도움 요청 목록을 조회
  @Get('nearby')
  async getNearbyHelpRequests(
    @Req() req: RequestWithUser,
    @Query('latitude', ParseFloatPipe) latitude: number,
    @Query('longitude', ParseFloatPipe) longitude: number,
  ) {
    return this.helpRequestService.waitForNearbyHelpRequests(
      req.user.userId,
      latitude,
      longitude,
    )
  }

  // 롱폴링: 내가 보낸 도움 요청이 수락되었는지 여부를 조회
  @Get('mine')
  async waitForMyHelpRequestUpdate(@Req() req: RequestWithUser) {
    return this.helpRequestService.waitForMyHelpRequestUpdate(req.user.userId)
  }
}
