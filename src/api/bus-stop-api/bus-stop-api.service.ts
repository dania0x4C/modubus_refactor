import { Injectable } from '@nestjs/common'
import { externalHttpClient } from 'src/lib/util/external-http'
import { TtlCache } from 'src/lib/util/ttl-cache'
import { BoardingInfo } from './Dto/busArrivalInfo'
import { BusArrivalInfo } from './Dto/busArriveInfo'
import { BusesArrivalInfo } from './Dto/busesArrivalInfo'
import { StationIdInfo } from './Dto/stationIdInfo'
import {
  ArrivingBus,
  NearbyStation,
  StationArrival,
  StationSearchResult,
} from './Dto/stationArrival'
import {
  MOCK_NEARBY_STATIONS,
  mockArrivals,
  mockSearchStations,
} from './mock/seoul-bus-fixtures'
import { assertSeoulApiSuccess } from 'src/lib/util/seoul-bus-api'
import { externalApiCallCounter } from 'src/lib/util/api-call-counter'

const NEARBY_STATIONS_TTL_MS = 60 * 1000 // 좌표 근처의 정류장 목록은 자주 안 바뀜
const ARRIVAL_INFO_TTL_MS = 5 * 1000 // 도착정보는 실시간성이 중요하므로 아주 짧게만 캐싱(동시 조회 중복 제거용)
const STATION_SEARCH_TTL_MS = 10 * 60 * 1000 // 정류장 이름 검색 결과는 거의 바뀌지 않음
const SEOUL_BUS_API = 'http://ws.bus.go.kr/api/rest'

/** 서울 버스 API 키가 없을 때 고정 테스트 데이터로 동작한다 (실제 데이터 아님) */
export function isSeoulBusApiMock(): boolean {
  return process.env.BUS_API_MOCK === 'true'
}

@Injectable()
export class BusStopApiService {
  private readonly nearbyStationsCache = new TtlCache<string, StationIdInfo[]>(
    NEARBY_STATIONS_TTL_MS,
  )
  private readonly arrivalInfoCache = new TtlCache<string, BusArrivalInfo[]>(
    ARRIVAL_INFO_TTL_MS,
  )
  private readonly nearbyStationListCache = new TtlCache<string, NearbyStation[]>(
    NEARBY_STATIONS_TTL_MS,
  )
  private readonly stationArrivalsCache = new TtlCache<string, StationArrival[]>(
    ARRIVAL_INFO_TTL_MS,
  )
  private readonly stationSearchCache = new TtlCache<string, StationSearchResult[]>(
    STATION_SEARCH_TTL_MS,
  )

  // 앱용: 좌표 반경 내 서울 버스 정류장 목록 (가까운 순)
  async getNearbyStations(
    latitude: number,
    longitude: number,
    radiusMeters = 300,
  ): Promise<NearbyStation[]> {
    if (isSeoulBusApiMock()) return MOCK_NEARBY_STATIONS

    const cacheKey = `${latitude.toFixed(4)}:${longitude.toFixed(4)}:${radiusMeters}`
    return this.nearbyStationListCache.getOrFetch(cacheKey, async () => {
      const url = `${SEOUL_BUS_API}/stationinfo/getStationByPos?ServiceKey=${process.env.BUS_API_KEY}&tmX=${longitude}&tmY=${latitude}&radius=${radiusMeters}&resultType=json`
      externalApiCallCounter.increment('getStationByPos')
      const { data } = await externalHttpClient.get(url)
      assertSeoulApiSuccess(data?.msgHeader, '주변 정류장 조회')

      return (data.msgBody.itemList ?? [])
        .map((item: any) => ({
          arsId: item.arsId,
          stationId: item.stationId,
          stationNm: item.stationNm,
          distanceMeters: Number(item.dist),
        }))
        .sort((a: NearbyStation, b: NearbyStation) => a.distanceMeters - b.distanceMeters)
    })
  }

  // 앱용: 정류장 이름 검색 (서울 getStationByName)
  async searchStations(query: string): Promise<StationSearchResult[]> {
    if (isSeoulBusApiMock()) return mockSearchStations(query)

    // 같은 검색어는 캐시를 쓰고, 동시에 같은 검색어가 들어와도 외부 호출은 한 번만 한다
    return this.stationSearchCache.getOrFetch(query, async () => {
      const url = `${SEOUL_BUS_API}/stationinfo/getStationByName?ServiceKey=${process.env.BUS_API_KEY}&stSrch=${encodeURIComponent(query)}&resultType=json`
      externalApiCallCounter.increment('getStationByName')
      const { data } = await externalHttpClient.get(url)
      // 검색 결과가 없으면 서울 API는 headerCd 4("결과가 없습니다")를 준다
      if (data?.msgHeader?.headerCd === '4') return []
      assertSeoulApiSuccess(data?.msgHeader, '정류장 검색')

      return (data.msgBody.itemList ?? []).map((item: any) => ({
        arsId: item.arsId,
        stationId: item.stId,
        stationNm: item.stNm,
      }))
    })
  }

  // 앱용: 정류장에 도착 예정인 노선별 버스 (차량번호·저상 여부 포함)
  async getStationArrivals(arsId: string): Promise<StationArrival[]> {
    if (isSeoulBusApiMock()) return mockArrivals(arsId)

    return this.stationArrivalsCache.getOrFetch(arsId, async () => {
      const url = `${SEOUL_BUS_API}/stationinfo/getStationByUid?ServiceKey=${process.env.BUS_API_KEY}&arsId=${arsId}&resultType=json`
      externalApiCallCounter.increment('getStationByUid')
      const { data } = await externalHttpClient.get(url)
      assertSeoulApiSuccess(data?.msgHeader, '정류장 도착 정보 조회')

      return (data.msgBody.itemList ?? []).map((item: any) => ({
        routeNm: item.rtNm,
        busRouteId: item.busRouteId,
        stId: item.stId,
        stationNm: item.stNm,
        staOrd: item.staOrd,
        direction: item.adirection ?? '', // nxtStn은 다음 정류장 '순번'이라 방향 표시에 쓰지 않는다
        first: toArrivingBus(item.arrmsg1, item.plainNo1, item.vehId1, item.busType1),
        second: toArrivingBus(item.arrmsg2, item.plainNo2, item.vehId2, item.busType2),
      }))
    })
  }

  // Fetches bus stations near a given GPS location
  async busToStation(
    gpsLati: number,
    gpsLong: number,
  ): Promise<StationIdInfo[]> {
    // 좌표를 소수점 4자리(약 11m)로 반올림해 미세하게 다른 좌표도 같은 캐시를 공유하게 한다
    const cacheKey = `${gpsLati.toFixed(4)}:${gpsLong.toFixed(4)}`

    return this.nearbyStationsCache.getOrFetch(cacheKey, async () => {
      const url = `http://ws.bus.go.kr/api/rest/stationinfo/getStationByPos?ServiceKey=${process.env.BUS_API_KEY}&tmX=${gpsLong}&tmY=${gpsLati}&radius=500&resultType=json`

      try {
        const response = await externalHttpClient.get(url)
        const data = response.data

        return data.msgBody.itemList.map((item: any) => ({
          arsId: item.arsId,
          stationNm: item.stationNm,
          stationId: item.stationId,
        }))
      } catch (error) {
        console.error('Error fetching bus station info:', error)
        throw new Error('Failed to fetch bus station info')
      }
    })
  }

  // Fetches bus arrival information for a given station
  async busArrivalInfo(arsId: string): Promise<BusArrivalInfo[]> {
    return this.arrivalInfoCache.getOrFetch(arsId, async () => {
      const url = `http://ws.bus.go.kr/api/rest/stationinfo/getStationByUid?ServiceKey=${process.env.BUS_API_KEY}&arsId=${arsId}&resultType=json`
      try {
        const response = await externalHttpClient.get(url)
        const data = response.data

        // 필요한 데이터를 추출
        const items = data.msgBody.itemList

        // 필요한 정보를 배열로 변환
        return items.map((item) => ({
          staOrd: item.staOrd, // ord 번호
          busRouteId: item.busRouteId, // 노선 번호
          arrmsg1: item.arrmsg1, // 도착정보
          rtNm: item.rtNm, // 노선 명
        }))
      } catch (error) {
        console.error('Failed to fetch bus station information:', error)
        throw new Error('Failed to fetch bus station information')
      }
    })
  }

  // Provides information about the bus to board
  async BoardBusInfo(
    cityCode: string, // 정류장
    nodeId: string,
    routeId: string,
  ): Promise<BoardingInfo[]> {
    const serviceKey = process.env.BUS_API_KEY

    const url = `https://apis.data.go.kr/1613000/ArvlInfoInqireService/getSttnAcctoSpcifyRouteBusArvlPrearngeInfoList?serviceKey=${serviceKey}&pageNo=1&numOfRows=10&_type=json&cityCode=${cityCode}&nodeId=${nodeId}&routeId=${routeId}`

    try {
      const response = await externalHttpClient.get(url)
      const data = response.data

      const item = data?.response?.body?.items?.item

      if (item) {
        const busArrivalInfos: BoardingInfo[] = [
          {
            arrprevstationcnt: item.arrprevstationcnt,
            vehicletp: item.routetp,
            arrtime: item.arrtime,
            routeno: item.routeno.toString(),
          },
        ]

        return busArrivalInfos
      } else {
        throw new Error('Invalid response format')
      }
    } catch (error) {
      console.error('Failed to fetch bus arrival information:', error)
      throw new Error('Failed to fetch bus arrival information')
    }
  }
  async SeoulBoardBusInfo(
    ord: number, // 정류장 순번
    stId: string, // 정류소 고유 ID
    routeId: string, // 버스 노선 ID
  ): Promise<BusesArrivalInfo> {
    const serviceKey = process.env.BUS_API_KEY // 환경 변수에서 API 키 로드

    const url = `http://ws.bus.go.kr/api/rest/arrive/getArrInfoByRoute?serviceKey=${serviceKey}&stId=${stId}&busRouteId=${routeId}&ord=${ord}&resultType=json`

    try {
      const response = await externalHttpClient.get(url)

      // JSON 형식 데이터 처리
      const result = response.data

      // msgBody와 itemList에서 데이터를 추출
      const itemList = result.msgBody.itemList[0]

      if (itemList) {
        // 버스 도착 정보를 반환
        const busArrivalInfos: BusesArrivalInfo = {
          arrmsg1: itemList.arrmsg1, // 첫번째 버스 도착시간
          busId1: itemList.vehId1,
          vehicleno1: itemList.plainNo1,
          arrmsg2: itemList.arrmsg2, // 두번째 버스 도착시간
          busId2: itemList.vehId2,
          vehicleno2: itemList.plainNo2,
          busRouteAbrv: itemList.busRouteAbrv, // 버스 노선 약어
          busType1: itemList.busType1, // 노선 타입
          busType2: itemList.busType2,
        }
        return busArrivalInfos
      } else {
        throw new Error('No bus arrival information found')
      }
    } catch (error) {
      console.error('Failed to fetch bus arrival information:', error)
      throw new Error('Failed to fetch bus arrival information')
    }
  }
}

const blank = (v: unknown): string | null => {
  const s = typeof v === 'string' ? v.trim() : ''
  return s && s !== '0' ? s : null
}

/**
 * 서울 도착 정보 한 칸 → 앱용 버스. 실제 응답(2026-10 확인)은 차량번호(plainNo)가 비어 있고 차량 ID(vehId)만 있는 경우가 많다.
 * 운행종료·도착 정보 없음이면 null, 그 밖에는 차량을 몰라도 도착 안내 문구는 보여준다.
 */
function toArrivingBus(
  arrmsg: string,
  plainNo: string,
  vehId: string,
  busType: string,
): ArrivingBus | null {
  const msg = (arrmsg ?? '').trim()
  if (!msg || msg.includes('운행종료') || msg.includes('도착정보 없음')) return null
  const plate = blank(plainNo)
  return {
    arrmsg: msg,
    vehicleno: plate ?? blank(vehId),
    plateNo: plate,
    lowFloor: busType === '1',
  }
}
