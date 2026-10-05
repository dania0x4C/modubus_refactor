import {
  BadRequestException,
  ConflictException,
  Injectable,
  NotFoundException,
  OnModuleDestroy,
  OnModuleInit,
} from '@nestjs/common'
import { EventEmitter } from 'events'
import { HelpMessage, HelpRequest, PrismaClient } from '@prisma/client'
import { getDistance } from 'geolib'
import { CreateHelpRequestDto } from './Dto/create-help-request.dto'
import {
  HelpMessageView,
  HelpRequestDetail,
  HelpingRequest,
  MyHelpRequestStatus,
  NearbyHelpRequest,
  SameBusHelpRequest,
  SameBusMatchType,
} from './Dto/nearbyHelpRequest'
import { longPoll } from 'src/lib/util/long-poll'
import {
  HELP_NEEDS,
  isQuickMessageFor,
  parseNeeds,
  QUICK_MESSAGES,
  quickMessageText,
} from './quick-messages'

const NOTE_MAX_LENGTH = 60
type HelpRequestWithMessages = HelpRequest & { messages: HelpMessage[] }

const LONG_POLL_TIMEOUT_MS = 25_000
const POLL_INTERVAL_MS = 3_000
const NEARBY_RADIUS_METERS = 50
const HELP_REQUEST_CHANGED_EVENT = 'help-request-changed'
const ACTIVE_STATUSES: HelpRequest['status'][] = ['PENDING', 'ACCEPTED']
// 아무도 수락하지 않은 요청은 10분 뒤 만료된다 (수락된 요청은 만료하지 않는다)
export const PENDING_TTL_MS = 10 * 60 * 1000
const EXPIRE_SWEEP_INTERVAL_MS = 30_000

@Injectable()
export class HelpRequestService implements OnModuleInit, OnModuleDestroy {
  private readonly changeEmitter = new EventEmitter()
  private expireTimer: NodeJS.Timeout | null = null

  constructor(private readonly prisma: PrismaClient) {
    this.changeEmitter.setMaxListeners(0)
  }

  onModuleInit() {
    this.expireTimer = setInterval(() => {
      this.expireStaleRequests().catch(() => undefined)
    }, EXPIRE_SWEEP_INTERVAL_MS)
    this.expireTimer.unref()
  }

  onModuleDestroy() {
    if (this.expireTimer) clearInterval(this.expireTimer)
  }

  /**
   * 10분 지난 대기 요청을 EXPIRED로 바꾼다 (매칭 실패율 측정을 위해 지우지 않고 상태로 남긴다).
   * 주기적으로 돌고, 조회·생성 직전에도 호출해 30초 주기 사이의 오차를 없앤다.
   */
  async expireStaleRequests(): Promise<number> {
    const result = await this.prisma.helpRequest.updateMany({
      where: { status: 'PENDING', createdAt: { lt: this.pendingCutoff() } },
      data: { status: 'EXPIRED', finishedAt: new Date() },
    })
    if (result.count > 0) this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return result.count
  }

  private pendingCutoff(): Date {
    return new Date(Date.now() - PENDING_TTL_MS)
  }

  // 도움 요청 생성: "~번 버스 탈 거니까 도와주세요"를 주변에 브로드캐스트하기 위한 요청 등록
  async createHelpRequest(
    requesterId: number,
    dto: CreateHelpRequestDto,
  ): Promise<HelpRequest> {
    if (!dto.routnm || !dto.stationName) {
      throw new BadRequestException('노선번호와 정류장 이름은 필수입니다')
    }
    // 위경도는 지오펜싱 매칭에만 필요하므로 선택이지만, 보낼 거면 둘 다 보내야 한다
    const hasLatitude = dto.latitude !== undefined && dto.latitude !== null
    const hasLongitude = dto.longitude !== undefined && dto.longitude !== null
    if (hasLatitude !== hasLongitude) {
      throw new BadRequestException('위도와 경도는 함께 보내야 합니다')
    }
    if (hasLatitude) {
      this.assertValidCoordinate(dto.latitude, dto.longitude)
    }

    const needs = dto.needs ?? []
    if (!Array.isArray(needs) || needs.some((n) => !(HELP_NEEDS as string[]).includes(n))) {
      throw new BadRequestException(`도움 유형은 ${HELP_NEEDS.join(', ')} 중에서 골라야 합니다`)
    }
    const note = dto.note?.trim() || null
    if (note && note.length > NOTE_MAX_LENGTH) {
      throw new BadRequestException(`인상착의 메모는 ${NOTE_MAX_LENGTH}자 이내로 적어 주세요`)
    }

    await this.expireStaleRequests()
    const existing = await this.prisma.helpRequest.findFirst({
      where: { requesterId, status: { in: ACTIVE_STATUSES } },
    })
    if (existing) {
      throw new ConflictException('이미 진행 중인 도움 요청이 있습니다')
    }

    const helpRequest = await this.prisma.helpRequest.create({
      data: {
        requesterId,
        routnm: dto.routnm,
        vehicleno: dto.vehicleno || null,
        stationName: dto.stationName,
        needs: [...new Set(needs)].join(','),
        note,
        latitude: hasLatitude ? dto.latitude : null,
        longitude: hasLongitude ? dto.longitude : null,
      },
    })

    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return helpRequest
  }

  /** 요청 종료: 도우미가 수락한 뒤면 '완료', 수락 전이면 '취소'로 구분해 남긴다 (완료율 측정용) */
  async cancelMyHelpRequest(
    requesterId: number,
  ): Promise<{ status: HelpRequest['status'] }> {
    const existing = await this.prisma.helpRequest.findFirst({
      where: { requesterId, status: { in: ACTIVE_STATUSES } },
    })
    if (!existing) {
      throw new NotFoundException('진행 중인 도움 요청이 없습니다')
    }

    const status = existing.status === 'ACCEPTED' ? 'COMPLETED' : 'CANCELLED'
    await this.prisma.helpRequest.update({
      where: { id: existing.id },
      data: { status, finishedAt: new Date() },
    })

    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return { status }
  }

  // 주변 이용자가 도움 요청을 수락. 동시 수락 경쟁은 조건부 업데이트로 방지한다.
  async acceptHelpRequest(
    helperId: number,
    helpRequestId: number,
  ): Promise<HelpRequest> {
    const target = await this.prisma.helpRequest.findUnique({
      where: { id: helpRequestId },
    })
    if (!target) {
      throw new NotFoundException('존재하지 않는 도움 요청입니다')
    }
    if (target.requesterId === helperId) {
      throw new ConflictException('본인의 요청은 수락할 수 없습니다')
    }
    const alreadyHelping = await this.prisma.helpRequest.findFirst({
      where: { helperId, status: 'ACCEPTED' },
    })
    if (alreadyHelping) {
      throw new ConflictException('이미 돕고 있는 요청이 있습니다')
    }

    const result = await this.prisma.helpRequest.updateMany({
      where: {
        id: helpRequestId,
        status: 'PENDING',
        createdAt: { gte: this.pendingCutoff() },
      },
      data: { status: 'ACCEPTED', helperId, acceptedAt: new Date() },
    })
    if (result.count === 0) {
      throw new ConflictException('이미 처리된 요청입니다')
    }

    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return this.prisma.helpRequest.findUniqueOrThrow({
      where: { id: helpRequestId },
    })
  }

  /** 빠른 메시지 문구 목록 (앱이 버튼을 그릴 때 쓴다) */
  getQuickMessages() {
    return QUICK_MESSAGES
  }

  /**
   * 수락된 요청에서 요청자·도우미가 빠른 메시지를 보낸다.
   * 보내는 사람의 역할(요청자/도우미)에 맞는 문구 코드만 허용한다.
   */
  async sendMessage(userId: number, helpRequestId: number, code: string): Promise<HelpMessageView> {
    const request = await this.prisma.helpRequest.findUnique({ where: { id: helpRequestId } })
    if (!request || (request.requesterId !== userId && request.helperId !== userId)) {
      throw new NotFoundException('내 도움 요청이 아닙니다')
    }
    if (request.status !== 'ACCEPTED') {
      throw new ConflictException('도우미가 연결된 요청에서만 메시지를 보낼 수 있습니다')
    }
    const role = request.requesterId === userId ? 'requester' : 'helper'
    if (!isQuickMessageFor(role, code)) {
      throw new BadRequestException('보낼 수 없는 메시지입니다')
    }

    const message = await this.prisma.helpMessage.create({
      data: { helpRequestId, senderId: userId, code },
    })
    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return {
      id: message.id,
      code,
      text: quickMessageText(code)!,
      from: role,
      createdAt: message.createdAt,
    }
  }

  /** 내가 도와서 완료된 횟수 */
  async getHelperStats(helperId: number): Promise<{ helpedCount: number }> {
    const helpedCount = await this.prisma.helpRequest.count({
      where: { helperId, status: 'COMPLETED' },
    })
    return { helpedCount }
  }

  /** 도우미가 도움을 마쳤다고 완료 처리 (요청자도 DELETE로 완료할 수 있다) */
  async completeByHelper(helperId: number, helpRequestId: number): Promise<void> {
    const result = await this.prisma.helpRequest.updateMany({
      where: { id: helpRequestId, helperId, status: 'ACCEPTED' },
      data: { status: 'COMPLETED', finishedAt: new Date() },
    })
    if (result.count === 0) {
      throw new NotFoundException('돕고 있는 요청이 아닙니다')
    }
    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
  }

  /** 도우미가 사정이 생겨 못 돕게 됨: 요청을 다시 대기 상태로 돌려 다른 사람이 수락할 수 있게 한다 */
  async releaseHelpRequest(
    helperId: number,
    helpRequestId: number,
  ): Promise<void> {
    const result = await this.prisma.helpRequest.updateMany({
      where: { id: helpRequestId, helperId, status: 'ACCEPTED' },
      data: { status: 'PENDING', helperId: null, acceptedAt: null },
    })
    if (result.count === 0) {
      throw new NotFoundException('돕고 있는 요청이 아닙니다')
    }
    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
  }

  /**
   * 내가 도우미로 수락해 진행 중인 요청. 없으면 null.
   * wait=true면 롱폴링: 요청자가 완료·취소하거나 내가 내려놓는 등 바뀔 때까지(최대 25초) 기다린다.
   */
  async getHelping(helperId: number, wait: boolean): Promise<HelpingRequest | null> {
    let latest = await this.findHelping(helperId)
    if (!wait) return latest

    await longPoll<string>({
      emitter: this.changeEmitter,
      event: HELP_REQUEST_CHANGED_EVENT,
      timeoutMs: LONG_POLL_TIMEOUT_MS,
      pollIntervalMs: POLL_INTERVAL_MS,
      initial: JSON.stringify(latest),
      fetchSnapshot: async () => {
        latest = await this.findHelping(helperId)
        return JSON.stringify(latest)
      },
      hasChanged: (previous, current) => previous !== current,
    })
    return latest
  }

  private async findHelping(helperId: number): Promise<HelpingRequest | null> {
    const request = await this.prisma.helpRequest.findFirst({
      where: { helperId, status: 'ACCEPTED' },
      include: { messages: { orderBy: { id: 'asc' } } },
    })
    if (!request) return null
    return {
      id: request.id,
      routnm: request.routnm,
      vehicleno: request.vehicleno,
      stationName: request.stationName,
      acceptedAt: request.acceptedAt,
      ...this.toDetail(request),
      messages: this.toMessages(request),
    }
  }

  /**
   * 롱폴링: 내 위치 기준 반경 내의 대기 중인 도움 요청 목록이 바뀌거나 타임아웃될 때까지 대기한다.
   */
  async waitForNearbyHelpRequests(
    excludeUserId: number,
    latitude: number,
    longitude: number,
    wait = true,
  ): Promise<NearbyHelpRequest[]> {
    this.assertValidCoordinate(latitude, longitude)

    let latest = await this.findNearbyPendingRequests(
      excludeUserId,
      latitude,
      longitude,
    )
    // 화면을 처음 열 때는 기다리지 않고 현재 목록을 바로 준다
    if (!wait) return latest

    await longPoll<string>({
      emitter: this.changeEmitter,
      event: HELP_REQUEST_CHANGED_EVENT,
      timeoutMs: LONG_POLL_TIMEOUT_MS,
      pollIntervalMs: POLL_INTERVAL_MS,
      initial: this.signatureOfNearby(latest),
      fetchSnapshot: async () => {
        latest = await this.findNearbyPendingRequests(
          excludeUserId,
          latitude,
          longitude,
        )
        return this.signatureOfNearby(latest)
      },
      hasChanged: (previous, current) => previous !== current,
    })

    return latest
  }

  /**
   * 롱폴링: 내가 예약/탑승 중인 버스와 같은 버스의 대기 중인 도움 요청 목록이 바뀌거나 타임아웃될 때까지 대기한다.
   * 예약/탑승 정보는 매 스냅샷마다 다시 읽어, 대기 중에 하차·취소되면 빈 목록으로 응답한다.
   */
  async waitForSameBusHelpRequests(
    helperId: number,
    wait = true,
  ): Promise<SameBusHelpRequest[]> {
    const boarding = await this.prisma.boarding.findUnique({
      where: { userId: helperId },
    })
    if (!boarding) {
      throw new NotFoundException('예약 또는 탑승 중인 버스가 없습니다')
    }

    let latest = await this.findSameBusPendingRequests(helperId)
    if (!wait) return latest

    await longPoll<string>({
      emitter: this.changeEmitter,
      event: HELP_REQUEST_CHANGED_EVENT,
      timeoutMs: LONG_POLL_TIMEOUT_MS,
      pollIntervalMs: POLL_INTERVAL_MS,
      initial: this.signatureOfSameBus(latest),
      fetchSnapshot: async () => {
        latest = await this.findSameBusPendingRequests(helperId)
        return this.signatureOfSameBus(latest)
      },
      hasChanged: (previous, current) => previous !== current,
    })

    return latest
  }

  /** 롱폴링: 내가 보낸 도움 요청의 상태(수락 여부)가 바뀌거나 타임아웃될 때까지 대기한다. */
  async waitForMyHelpRequestUpdate(
    requesterId: number,
    wait = true,
  ): Promise<MyHelpRequestStatus> {
    await this.expireStaleRequests()
    const initial = await this.getMyActiveHelpRequest(requesterId)
    if (!initial) {
      throw new NotFoundException('진행 중인 도움 요청이 없습니다')
    }
    if (!wait) return initial

    // 진행 중이던 바로 그 요청을 끝까지 따라간다: 완료·만료·취소되면 그 최종 상태를 한 번 돌려준다
    let latest = initial

    await longPoll<string>({
      emitter: this.changeEmitter,
      event: HELP_REQUEST_CHANGED_EVENT,
      timeoutMs: LONG_POLL_TIMEOUT_MS,
      pollIntervalMs: POLL_INTERVAL_MS,
      initial: JSON.stringify(initial),
      fetchSnapshot: async () => {
        latest = (await this.getHelpRequestStatus(initial.id)) ?? initial
        return JSON.stringify(latest)
      },
      hasChanged: (previous, current) => previous !== current,
    })

    return latest
  }

  private async findNearbyPendingRequests(
    excludeUserId: number,
    latitude: number,
    longitude: number,
  ): Promise<NearbyHelpRequest[]> {
    const pendingRequests = await this.prisma.helpRequest.findMany({
      where: {
        status: 'PENDING',
        createdAt: { gte: this.pendingCutoff() },
        requesterId: { not: excludeUserId },
        latitude: { not: null },
        longitude: { not: null },
      },
    })

    return pendingRequests
      .map((request) => ({
        id: request.id,
        routnm: request.routnm,
        stationName: request.stationName,
        status: request.status,
        ...this.toDetail(request),
        distanceMeters: getDistance(
          { latitude, longitude },
          { latitude: request.latitude, longitude: request.longitude },
        ),
      }))
      .filter((request) => request.distanceMeters <= NEARBY_RADIUS_METERS)
      .sort((a, b) => a.distanceMeters - b.distanceMeters)
  }

  // 차량번호가 지정된 요청은 같은 차량끼리만, 지정되지 않은 요청은 같은 노선끼리 매칭한다
  private async findSameBusPendingRequests(
    helperId: number,
  ): Promise<SameBusHelpRequest[]> {
    const boarding = await this.prisma.boarding.findUnique({
      where: { userId: helperId },
      include: { bus: true },
    })
    if (!boarding) return []

    const { vehicleno, routnm } = boarding.bus
    const pendingRequests = await this.prisma.helpRequest.findMany({
      where: {
        status: 'PENDING',
        createdAt: { gte: this.pendingCutoff() },
        requesterId: { not: helperId },
        OR: [{ vehicleno }, { vehicleno: null, routnm }],
      },
      orderBy: { createdAt: 'asc' },
    })

    return pendingRequests
      .map((request) => ({
        id: request.id,
        routnm: request.routnm,
        vehicleno: request.vehicleno,
        stationName: request.stationName,
        matchType: (request.vehicleno ? 'VEHICLE' : 'ROUTE') as SameBusMatchType,
        status: request.status,
        ...this.toDetail(request),
      }))
      .sort((a, b) =>
        a.matchType === b.matchType ? 0 : a.matchType === 'VEHICLE' ? -1 : 1,
      )
  }

  private signatureOfSameBus(requests: SameBusHelpRequest[]): string {
    return JSON.stringify(
      requests.map((request) => `${request.id}:${request.status}`),
    )
  }

  private async getMyActiveHelpRequest(
    requesterId: number,
  ): Promise<MyHelpRequestStatus | null> {
    const request = await this.prisma.helpRequest.findFirst({
      where: { requesterId, status: { in: ACTIVE_STATUSES } },
      include: { messages: { orderBy: { id: 'asc' } } },
    })
    return request ? this.toStatus(request) : null
  }

  private async getHelpRequestStatus(id: number): Promise<MyHelpRequestStatus | null> {
    const request = await this.prisma.helpRequest.findUnique({
      where: { id },
      include: { messages: { orderBy: { id: 'asc' } } },
    })
    return request ? this.toStatus(request) : null
  }

  private toDetail(request: HelpRequest): HelpRequestDetail {
    return {
      needs: parseNeeds(request.needs),
      note: request.note,
      createdAt: request.createdAt,
    }
  }

  private toMessages(request: HelpRequestWithMessages): HelpMessageView[] {
    return request.messages.map((m) => ({
      id: m.id,
      code: m.code,
      text: quickMessageText(m.code) ?? '',
      from: m.senderId === request.requesterId ? 'requester' : 'helper',
      createdAt: m.createdAt,
    }))
  }

  private toStatus(request: HelpRequestWithMessages): MyHelpRequestStatus {
    return {
      id: request.id,
      status: request.status,
      helperId: request.helperId,
      // 대기 중일 때만 만료 시각이 의미 있다 (화면에 "N분 뒤 만료" 표시용)
      expiresAt:
        request.status === 'PENDING'
          ? new Date(request.createdAt.getTime() + PENDING_TTL_MS)
          : null,
      messages: this.toMessages(request),
    }
  }

  private signatureOfNearby(requests: NearbyHelpRequest[]): string {
    return JSON.stringify(
      requests.map((request) => `${request.id}:${request.status}`),
    )
  }

  private assertValidCoordinate(latitude: number, longitude: number): void {
    const isValid =
      Number.isFinite(latitude) &&
      Number.isFinite(longitude) &&
      Math.abs(latitude) <= 90 &&
      Math.abs(longitude) <= 180

    if (!isValid) {
      throw new BadRequestException('올바르지 않은 위치 정보입니다')
    }
  }
}
