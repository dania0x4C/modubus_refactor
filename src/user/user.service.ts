import { DisableType, PrismaClient, Require } from '@prisma/client'
import { UpdateUserDto } from './dto/user.dto'
import { HttpException, HttpStatus, Injectable } from '@nestjs/common'
import { JwtService } from '@nestjs/jwt'
import { UserFavoriteDto } from './dto/user-favorite.dto'

@Injectable()
export class UserService {
  constructor(
    private readonly prisma: PrismaClient,
    private readonly jwtService: JwtService,
  ) {}

  /** 앱 '내 정보': 장애 유형과 기본 도움 유형 */
  async getProfile(userId: number) {
    const user = await this.prisma.user.findUniqueOrThrow({
      where: { id: userId },
      include: { requires: true },
    })
    return {
      id: user.id,
      disableType: user.disableType,
      needs: [...new Set(user.requires.map((r) => r.require))],
    }
  }

  /** 앱 '내 정보' 저장: 기본 도움 유형은 통째로 교체한다 */
  async updateProfile(
    userId: number,
    data: { disableType?: DisableType; needs?: Require[] },
  ) {
    if (data.disableType && !Object.values(DisableType).includes(data.disableType)) {
      throw new HttpException('알 수 없는 유형입니다', HttpStatus.BAD_REQUEST)
    }
    if (data.needs && data.needs.some((n) => !Object.values(Require).includes(n))) {
      throw new HttpException('알 수 없는 도움 유형입니다', HttpStatus.BAD_REQUEST)
    }

    await this.prisma.$transaction(async (tx) => {
      if (data.disableType) {
        await tx.user.update({ where: { id: userId }, data: { disableType: data.disableType } })
      }
      if (data.needs) {
        await tx.userRequire.deleteMany({ where: { userId } })
        await tx.userRequire.createMany({
          data: [...new Set(data.needs)].map((require) => ({ userId, require })),
        })
      }
    })
    return this.getProfile(userId)
  }

  /** 등록된 유저인 경우 true, 등록되지 않은 유저인 경우 false 반환 */
  async isFingerprintRegistered(fingerprint: string) {
    const user = await this.prisma.user.findFirst({
      where: {
        fingerprint,
      },
      select: {
        id: true,
      },
    })

    return user ? true : false
  }

  async getUsers() {
    return await this.prisma.user.findMany()
  }

  async issueJwtTokens(fingerprint: string) {
    const userId = (
      await this.prisma.user.findFirst({
        where: {
          fingerprint,
        },
        select: {
          id: true,
        },
      })
    ).id

    return await this.createJwtTokens(userId, fingerprint)
  }

  async reissueAccessToken(refreshToken: string) {
    const { userId, fingerprint } = await this.jwtService.verifyAsync(
      refreshToken,
      {
        secret: process.env.JWT_SECRET,
      },
    )

    return await this.createJwtTokens(userId, fingerprint)
  }

  async createJwtTokens(userId: number, fingerprint: string) {
    const accessToken = await this.jwtService.signAsync(
      { userId, fingerprint },
      {
        expiresIn: '10m',
      },
    )
    const refreshToken = await this.jwtService.signAsync(
      { userId, fingerprint },
      {
        expiresIn: '14d',
      },
    )

    return {
      accessToken,
      refreshToken,
    }
  }

  // 같은 기기에서 check-device가 동시에 두 번 들어오면(앱 첫 실행) 둘 다 생성을 시도한다.
  // Prisma upsert도 원자적이지 않아 유니크 제약 에러(P2002)가 날 수 있으므로, 그 경우 이미 만들어진 사용자를 쓴다.
  async createUser(fingerprint: string) {
    try {
      return await this.prisma.user.create({ data: { fingerprint } })
    } catch (error) {
      if (error?.code === 'P2002') {
        return this.prisma.user.findUniqueOrThrow({ where: { fingerprint } })
      }
      throw error
    }
  }

  async updateUser(userId: number, updateUserDto: UpdateUserDto) {
    const user = await this.prisma.user.update({
      where: {
        id: userId,
      },
      data: {
        ...updateUserDto,
      },
    })

    return user
  }

  async deleteUser(userId: number) {
    return await this.prisma.user.delete({
      where: {
        id: userId,
      },
    })
  }
}

@Injectable()
export class UserFavoriteService {
  constructor(private readonly prisma: PrismaClient) {}

  async getUserFavorites(userId: number) {
    return await this.prisma.userFavorite.findMany({
      where: {
        userId,
      },
    })
  }

  async createUserFavorite(userId: number, userFavoriteDto: UserFavoriteDto) {
    // 같은 정류장의 같은 노선을 두 번 누르면 새로 만들지 않고 기존 것을 돌려준다
    const existing = await this.prisma.userFavorite.findFirst({
      where: {
        userId,
        routnm: userFavoriteDto.routnm,
        startNodeId: userFavoriteDto.startNodeId,
      },
    })
    if (existing) return existing

    return await this.prisma.userFavorite.create({
      data: {
        userId,
        routnm: userFavoriteDto.routnm,
        startNodeId: userFavoriteDto.startNodeId,
        endNodeId: userFavoriteDto.endNodeId ?? '',
        stationName: userFavoriteDto.stationName ?? null,
      },
    })
  }

  async deleteUserFavorite(userId: number, userFavoriteId: number) {
    return await this.prisma.userFavorite.delete({
      where: {
        id: userFavoriteId,
        userId,
      },
    })
  }
}

@Injectable()
export class UserNeedsService {
  constructor(private readonly prisma: PrismaClient) {}

  async getUserNeeds(userId: number) {
    return await this.prisma.userRequire.findMany({
      where: {
        userId,
      },
    })
  }

  async createUserNeeds(userId: number, require: Require) {
    const userRequire = await this.prisma.userRequire.findFirst({
      where: {
        userId,
        require,
      },
    })

    // 이미 유저가 해당 타입의 요청사항을 등록한 경우
    if (userRequire) {
      throw new HttpException(
        'User already registered this kind of user-needs',
        HttpStatus.CONFLICT,
      )
    }

    return await this.prisma.userRequire.create({
      data: {
        userId,
        require,
      },
    })
  }

  async deleteUserNeeds(userId: number, userRequireId: number) {
    return await this.prisma.userRequire.delete({
      where: {
        id: userRequireId,
        userId,
      },
    })
  }
}
