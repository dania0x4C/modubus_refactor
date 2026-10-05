import { BadRequestException, HttpException, HttpStatus, Injectable } from '@nestjs/common'
import { externalHttpClient } from 'src/lib/util/external-http'
import { TtlCache } from 'src/lib/util/ttl-cache'
import { externalApiCallCounter } from 'src/lib/util/api-call-counter'
import { BusStopApiService } from 'src/api/bus-stop-api/bus-stop-api.service'
import { BusLeg, PlaceResult, RouteLeg, RoutePlan } from './Dto/route-plan'
import { mockRoutePlans, mockSearchPlaces } from './mock/route-fixtures'
import { TrafficService } from 'src/traffic/traffic.service'

const PLACE_SEARCH_TTL_MS = 10 * 60 * 1000 // 장소 검색 결과는 자주 안 바뀜
const ROUTE_PLAN_TTL_MS = 5 * 60 * 1000 // 같은 출발·도착(약 11m 단위) 경로는 5분간 재사용
const MAX_PLANS = 5
// ODsay Basic 요금제는 하루 30건. 한도를 넘는 호출이 나가지 않도록 서버가 직접 센다 (ODSAY_DAILY_LIMIT로 조정)
const DEFAULT_ODSAY_DAILY_LIMIT = 30
export const ROUTE_LIMIT_MESSAGE =
  '오늘 길찾기 검색 한도를 다 썼어요. 내일 다시 시도해 주세요. 정류장 도착 정보와 도움 요청은 계속 쓸 수 있어요.'
const ROUTE_UNAVAILABLE_MESSAGE = '지금은 길찾기 서비스에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.'
const ODSAY_URL = 'https://api.odsay.com/v1/api/searchPubTransPathT'
const KAKAO_KEYWORD_URL = 'https://dapi.kakao.com/v2/local/search/keyword.json'
// 서울 영역(대략)으로 장소 검색을 제한한다: 서울 기준 서비스
const SEOUL_RECT = '126.76,37.41,127.19,37.70'

/** ODsay 키가 없을 때 경로만 테스트 데이터로 동작한다 (서울 버스 API·카카오와 따로 켜고 끈다) */
export function isRouteApiMock(): boolean {
  return process.env.ROUTE_API_MOCK === 'true'
}

/** 카카오 키가 없을 때 목적지 검색만 테스트 데이터로 동작한다 */
export function isPlaceApiMock(): boolean {
  return process.env.PLACE_API_MOCK === 'true'
}

/**
 * 길찾기: 목적지 검색(카카오) + 버스↔버스 환승 경로(ODsay, 버스만).
 * 외부 호출은 기존 최적화 방식(TTL 캐시 + in-flight 공유 + 호출량 계측)을 따른다.
 */
/** 한국 시간 기준 날짜 (ODsay 일일 한도는 날짜 단위) */
const kstDate = (now = Date.now()) => new Date(now + 9 * 60 * 60 * 1000).toISOString().slice(0, 10)

@Injectable()
export class RouteService {
  private readonly placeCache = new TtlCache<string, PlaceResult[]>(PLACE_SEARCH_TTL_MS)
  private readonly planCache = new TtlCache<string, RoutePlan[]>(ROUTE_PLAN_TTL_MS)
  private odsayUsage = { date: kstDate(), count: 0 }

  /** 오늘 ODsay 호출 수 (캐시로 처리된 검색은 세지 않는다) */
  getOdsayUsage(): { date: string; count: number; limit: number } {
    this.rollOdsayDay()
    return { ...this.odsayUsage, limit: this.odsayDailyLimit() }
  }

  private odsayDailyLimit(): number {
    const v = Number(process.env.ODSAY_DAILY_LIMIT)
    return Number.isFinite(v) && v > 0 ? v : DEFAULT_ODSAY_DAILY_LIMIT
  }

  private rollOdsayDay() {
    const today = kstDate()
    if (this.odsayUsage.date !== today) this.odsayUsage = { date: today, count: 0 }
  }

  /** 한도에 닿았으면 ODsay를 부르지 않고 안내한다. 부를 수 있으면 사용량을 1 올린다 */
  private reserveOdsayCall() {
    this.rollOdsayDay()
    if (this.odsayUsage.count >= this.odsayDailyLimit()) {
      throw new HttpException(ROUTE_LIMIT_MESSAGE, HttpStatus.TOO_MANY_REQUESTS)
    }
    this.odsayUsage.count += 1
  }

  constructor(
    private readonly busStopApiService: BusStopApiService,
    private readonly trafficService: TrafficService,
  ) {}

  async searchPlaces(query: string): Promise<{ isMock: boolean; places: PlaceResult[] }> {
    const q = (query ?? '').trim()
    if (q.length < 2) throw new BadRequestException('목적지를 두 글자 이상 입력해 주세요')
    if (isPlaceApiMock()) return { isMock: true, places: mockSearchPlaces(q) }

    const places = await this.placeCache.getOrFetch(q, async () => {
      externalApiCallCounter.increment('kakaoKeywordSearch')
      const { data } = await externalHttpClient.get(KAKAO_KEYWORD_URL, {
        params: { query: q, size: 10, rect: SEOUL_RECT },
        headers: { Authorization: `KakaoAK ${process.env.KAKAO_REST_API_KEY}` },
      })
      return (data?.documents ?? []).map((d: any) => ({
        name: d.place_name,
        address: d.road_address_name || d.address_name,
        latitude: Number(d.y),
        longitude: Number(d.x),
      }))
    })
    return { isMock: false, places }
  }

  /** 출발(위경도) → 도착(위경도) 버스 경로. 버스만(SearchPathType=2) 써서 버스↔버스 환승만 나온다 */
  async searchPlans(
    from: { latitude: number; longitude: number },
    to: { latitude: number; longitude: number; name?: string },
  ): Promise<{ isMock: boolean; plans: RoutePlan[] }> {
    for (const c of [from, to]) {
      if (!Number.isFinite(c.latitude) || !Number.isFinite(c.longitude)) {
        throw new BadRequestException('출발지와 도착지 위치가 필요합니다')
      }
    }
    if (isRouteApiMock()) {
      return { isMock: true, plans: await this.trafficService.annotate(mockRoutePlans(to.name ?? '[테스트] 도착지')) }
    }

    const key = [from.latitude, from.longitude, to.latitude, to.longitude].map((v) => v.toFixed(4)).join(':')
    const plans = await this.planCache.getOrFetch(key, async () => {
      this.reserveOdsayCall()
      externalApiCallCounter.increment('searchPubTransPathT')
      const { data } = await externalHttpClient.get(ODSAY_URL, {
        params: {
          SX: from.longitude,
          SY: from.latitude,
          EX: to.longitude,
          EY: to.latitude,
          SearchPathType: 2, // 버스만
          apiKey: process.env.ODSAY_KEY,
        },
      })
      const parsed = parseOdsayPlans(data)
      await this.fillMissingArsIds(parsed)
      return parsed
    })
    // 통제 판정은 캐시하지 않는다: 같은 경로라도 그 사이 통제가 시작·해제될 수 있다
    return { isMock: false, plans: await this.trafficService.annotate(plans) }
  }

  /**
   * ODsay는 BIS가 있는 지역에서만 정류장 번호(startArsID)를 준다. 빠진 구간은 타는 정류장 좌표 근처(100m)의
   * 서울 정류장 중 이름이 같은 곳(없으면 가장 가까운 곳)으로 채운다. 주변 정류장 조회는 기존 캐시를 그대로 쓴다.
   */
  private async fillMissingArsIds(plans: RoutePlan[]): Promise<void> {
    const legs = plans.flatMap((p) => p.legs).filter((l): l is BusLeg => l.type === 'BUS' && !l.startArsId)
    await Promise.all(
      legs.map(async (leg) => {
        try {
          const nearby = await this.busStopApiService.getNearbyStations(leg.startLatitude, leg.startLongitude, 100)
          const sameName = nearby.find((s) => normalize(s.stationNm) === normalize(leg.startName))
          leg.startArsId = (sameName ?? nearby[0])?.arsId ?? null
        } catch {
          leg.startArsId = null // 도착 정보 연결만 빠지고 경로 안내는 그대로 한다
        }
      }),
    )
  }
}

const normalize = (name: string) => name.replace(/[\s.·]/g, '')

/** ODsay 정류장 번호는 "02-123" 형식이라 서울 API의 arsId("02123")에 맞게 하이픈을 뗀다 */
const toArsId = (raw: unknown): string | null => {
  const v = typeof raw === 'string' ? raw.replace(/-/g, '').trim() : ''
  return /^\d{5}$/.test(v) ? v : null
}

/** ODsay searchPubTransPathT 응답 → 앱용 경로. 걷기·버스 구간을 순서대로 모두 남긴다 */
export function parseOdsayPlans(data: any): RoutePlan[] {
  const error = Array.isArray(data?.error) ? data.error[0] : data?.error
  if (error) {
    const code = String(error.code ?? '')
    const msg = String(error.msg ?? error.message ?? '')
    // -98: 출발지와 도착지가 가까움(700m 이내), -99: 검색 결과 없음 → 경로 없음으로 처리
    if (code === '-98' || code === '-99') return []
    // 호출 한도 초과로 보이는 응답은 사용자에게 한도 안내로 바꾼다
    if (/limit|exceed|quota|초과|한도/i.test(msg)) {
      throw new HttpException(ROUTE_LIMIT_MESSAGE, HttpStatus.TOO_MANY_REQUESTS)
    }
    // 키 인증 실패·서비스 비활성화 등: 원인은 서버 로그에 남기고 사용자에게는 일반 안내
    console.error(`ODsay 응답 오류 code=${code} msg=${msg}`)
    throw new HttpException(ROUTE_UNAVAILABLE_MESSAGE, HttpStatus.SERVICE_UNAVAILABLE)
  }

  const paths: any[] = data?.result?.path ?? []
  return paths.slice(0, MAX_PLANS).map((path) => {
    const legs: RouteLeg[] = (path.subPath ?? [])
      .map((sp: any): RouteLeg | null => {
        if (sp.trafficType === 3) {
          return { type: 'WALK', minutes: Number(sp.sectionTime ?? 0), distanceMeters: Number(sp.distance ?? 0) }
        }
        if (sp.trafficType === 2) {
          const stations: any[] = sp.passStopList?.stations ?? []
          return {
            type: 'BUS',
            busNos: (sp.lane ?? []).map((l: any) => String(l.busNo)),
            startName: sp.startName,
            startArsId: toArsId(sp.startArsID) ?? toArsId(stations[0]?.arsID),
            startLatitude: Number(sp.startY),
            startLongitude: Number(sp.startX),
            endName: sp.endName,
            endArsId: toArsId(sp.endArsID) ?? toArsId(stations[stations.length - 1]?.arsID),
            stationCount: Number(sp.stationCount ?? Math.max(stations.length - 1, 0)),
            minutes: Number(sp.sectionTime ?? 0),
            stops: stations.map((s) => s.stationName),
            stopArsIds: stations.map((s) => toArsId(s.arsID)),
          }
        }
        return null // 버스만 검색하므로 지하철(1)은 오지 않는다
      })
      .filter((l: RouteLeg | null): l is RouteLeg => l !== null && !(l.type === 'WALK' && l.minutes === 0))

    const busLegs = legs.filter((l) => l.type === 'BUS').length
    return {
      totalMinutes: Number(path.info?.totalTime ?? 0),
      transferCount: Math.max(busLegs - 1, 0),
      walkMinutes: legs.filter((l) => l.type === 'WALK').reduce((sum, l) => sum + l.minutes, 0),
      fare: Number(path.info?.payment ?? 0),
      legs,
    }
  })
}
