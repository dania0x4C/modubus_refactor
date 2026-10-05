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

  // 도움 요청 생성: "~번 버스 탈 거니까 도와주세요"를 주변/동일 버스 이용자에게 브로드캐스트
  // vehicleno를 보내면 동일 차량, 위경도를 보내면 지오펜싱으로도 매칭된다 (둘 다 선택)
  @Post()
  async createHelpRequest(
    @Req() req: RequestWithUser,
    @Body('routnm') routnm: string,
    @Body('stationName') stationName: string,
    @Body('vehicleno') vehicleno?: string,
    @Body('latitude') latitude?: number,
    @Body('longitude') longitude?: number,
    @Body('needs') needs?: string[],
    @Body('note') note?: string,
  ) {
    const dto: CreateHelpRequestDto = {
      routnm,
      stationName,
      vehicleno,
      latitude,
      longitude,
      needs,
      note,
    }
    return this.helpRequestService.createHelpRequest(req.user.userId, dto)
  }

  // 요청 종료: 수락 전이면 취소(CANCELLED), 수락 후면 완료(COMPLETED)
  @Delete()
  async cancelMyHelpRequest(@Req() req: RequestWithUser) {
    return this.helpRequestService.cancelMyHelpRequest(req.user.userId)
  }

  // 빠른 메시지 문구 목록 (요청자용·도우미용)
  @Get('quick-messages')
  getQuickMessages() {
    return this.helpRequestService.getQuickMessages()
  }

  // 내가 도와서 완료된 횟수
  @Get('stats')
  async getStats(@Req() req: RequestWithUser) {
    return this.helpRequestService.getHelperStats(req.user.userId)
  }

  // 수락된 요청에서 빠른 메시지 보내기 (요청자·도우미 모두)
  @Post(':id/messages')
  async sendMessage(
    @Req() req: RequestWithUser,
    @Param('id', ParseIntPipe) id: number,
    @Body('code') code: string,
  ) {
    return this.helpRequestService.sendMessage(req.user.userId, id, code)
  }

  // 도우미: 내가 수락해 진행 중인 요청 (wait=true면 롱폴링으로 변경을 기다림)
  @Get('helping')
  async getHelping(@Req() req: RequestWithUser, @Query('wait') wait?: string) {
    return this.helpRequestService.getHelping(req.user.userId, wait === 'true')
  }

  // 도우미: 도움 완료 (요청자도 DELETE로 완료할 수 있다)
  @Post(':id/complete')
  async completeHelpRequest(
    @Req() req: RequestWithUser,
    @Param('id', ParseIntPipe) id: number,
  ) {
    await this.helpRequestService.completeByHelper(req.user.userId, id)
    return { status: 'COMPLETED' }
  }

  // 도우미: 못 돕게 됨 → 요청을 다시 대기 상태로
  @Post(':id/release')
  async releaseHelpRequest(
    @Req() req: RequestWithUser,
    @Param('id', ParseIntPipe) id: number,
  ) {
    await this.helpRequestService.releaseHelpRequest(req.user.userId, id)
    return { message: 'Help request released.' }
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
    @Query('wait') wait?: string,
  ) {
    return this.helpRequestService.waitForNearbyHelpRequests(
      req.user.userId,
      latitude,
      longitude,
      wait !== 'false',
    )
  }

  // 롱폴링: 내가 예약/탑승 중인 버스와 같은 버스(차량 또는 노선)의 대기 중인 도움 요청 목록을 조회
  @Get('same-bus')
  async getSameBusHelpRequests(@Req() req: RequestWithUser, @Query('wait') wait?: string) {
    return this.helpRequestService.waitForSameBusHelpRequests(req.user.userId, wait !== 'false')
  }

  // 롱폴링: 내가 보낸 도움 요청이 수락되었는지 여부를 조회
  @Get('mine')
  async waitForMyHelpRequestUpdate(@Req() req: RequestWithUser, @Query('wait') wait?: string) {
    return this.helpRequestService.waitForMyHelpRequestUpdate(req.user.userId, wait !== 'false')
  }
}
