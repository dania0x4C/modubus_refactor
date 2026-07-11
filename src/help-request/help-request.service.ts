import {
  BadRequestException,
  ConflictException,
  Injectable,
  NotFoundException,
} from '@nestjs/common'
import { EventEmitter } from 'events'
import { HelpRequest, PrismaClient } from '@prisma/client'
import { getDistance } from 'geolib'
import { CreateHelpRequestDto } from './Dto/create-help-request.dto'
import { MyHelpRequestStatus, NearbyHelpRequest } from './Dto/nearbyHelpRequest'
import { longPoll } from 'src/lib/util/long-poll'

const LONG_POLL_TIMEOUT_MS = 25_000
const POLL_INTERVAL_MS = 3_000
const NEARBY_RADIUS_METERS = 50
const HELP_REQUEST_CHANGED_EVENT = 'help-request-changed'
const ACTIVE_STATUSES: HelpRequest['status'][] = ['PENDING', 'ACCEPTED']

@Injectable()
export class HelpRequestService {
  private readonly changeEmitter = new EventEmitter()

  constructor(private readonly prisma: PrismaClient) {
    this.changeEmitter.setMaxListeners(0)
  }

  // 도움 요청 생성: "~번 버스 탈 거니까 도와주세요"를 주변에 브로드캐스트하기 위한 요청 등록
  async createHelpRequest(
    requesterId: number,
    dto: CreateHelpRequestDto,
  ): Promise<HelpRequest> {
    this.assertValidCoordinate(dto.latitude, dto.longitude)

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
        stationName: dto.stationName,
        latitude: dto.latitude,
        longitude: dto.longitude,
      },
    })

    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return helpRequest
  }

  async cancelMyHelpRequest(requesterId: number): Promise<void> {
    const existing = await this.prisma.helpRequest.findFirst({
      where: { requesterId, status: { in: ACTIVE_STATUSES } },
    })
    if (!existing) {
      throw new NotFoundException('진행 중인 도움 요청이 없습니다')
    }

    await this.prisma.helpRequest.update({
      where: { id: existing.id },
      data: { status: 'CANCELLED' },
    })

    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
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

    const result = await this.prisma.helpRequest.updateMany({
      where: { id: helpRequestId, status: 'PENDING' },
      data: { status: 'ACCEPTED', helperId },
    })
    if (result.count === 0) {
      throw new ConflictException('이미 처리된 요청입니다')
    }

    this.changeEmitter.emit(HELP_REQUEST_CHANGED_EVENT)
    return this.prisma.helpRequest.findUniqueOrThrow({
      where: { id: helpRequestId },
    })
  }

  /**
   * 롱폴링: 내 위치 기준 반경 내의 대기 중인 도움 요청 목록이 바뀌거나 타임아웃될 때까지 대기한다.
   */
  async waitForNearbyHelpRequests(
    excludeUserId: number,
    latitude: number,
    longitude: number,
  ): Promise<NearbyHelpRequest[]> {
    this.assertValidCoordinate(latitude, longitude)

    let latest = await this.findNearbyPendingRequests(
      excludeUserId,
      latitude,
      longitude,
    )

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

  /** 롱폴링: 내가 보낸 도움 요청의 상태(수락 여부)가 바뀌거나 타임아웃될 때까지 대기한다. */
  async waitForMyHelpRequestUpdate(
    requesterId: number,
  ): Promise<MyHelpRequestStatus> {
    const initial = await this.getMyActiveHelpRequest(requesterId)
    if (!initial) {
      throw new NotFoundException('진행 중인 도움 요청이 없습니다')
    }

    let latest = initial

    await longPoll<string>({
      emitter: this.changeEmitter,
      event: HELP_REQUEST_CHANGED_EVENT,
      timeoutMs: LONG_POLL_TIMEOUT_MS,
      pollIntervalMs: POLL_INTERVAL_MS,
      initial: JSON.stringify(initial),
      fetchSnapshot: async () => {
        latest = (await this.getMyActiveHelpRequest(requesterId)) ?? initial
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
      where: { status: 'PENDING', requesterId: { not: excludeUserId } },
    })

    return pendingRequests
      .map((request) => ({
        id: request.id,
        routnm: request.routnm,
        stationName: request.stationName,
        status: request.status,
        distanceMeters: getDistance(
          { latitude, longitude },
          { latitude: request.latitude, longitude: request.longitude },
        ),
      }))
      .filter((request) => request.distanceMeters <= NEARBY_RADIUS_METERS)
      .sort((a, b) => a.distanceMeters - b.distanceMeters)
  }

  private async getMyActiveHelpRequest(
    requesterId: number,
  ): Promise<MyHelpRequestStatus | null> {
    const request = await this.prisma.helpRequest.findFirst({
      where: { requesterId, status: { in: ACTIVE_STATUSES } },
    })
    if (!request) return null

    return {
      id: request.id,
      status: request.status,
      helperId: request.helperId,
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
