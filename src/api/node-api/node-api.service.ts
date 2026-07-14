import { Injectable, HttpException, HttpStatus } from '@nestjs/common'
import { externalHttpClient } from 'src/lib/util/external-http'
import * as xml2js from 'xml2js' // 삭제 예정
import { Route, RouteDetail, RouteItem } from './Dto/route'
import { StartEndNode } from './Dto/startEndNode'
import { RouteVehiclePosition } from './Dto/routeVehiclePosition'
import { assertSeoulApiSuccess } from 'src/lib/util/seoul-bus-api'
import { TtlCache } from 'src/lib/util/ttl-cache'
import { externalApiCallCounter } from 'src/lib/util/api-call-counter'

const ROUTE_DETAILS_TTL_MS = 6 * 60 * 60 * 1000 // 노선의 정류장 목록은 하루 이틀 안에 거의 안 바뀜
const ROUTE_ID_TTL_MS = 6 * 60 * 60 * 1000 // 노선번호 -> 노선ID 매핑은 사실상 고정값

@Injectable()
export class NodeApiService {
  private readonly nodeIdByroutnm: string
  private readonly getRoute: string
  private readonly getSeoulIdByRoute: string
  private readonly getSeoulRoute: string
  private readonly getStartEndNode: string
  private readonly getSeoulStartEndNode: string
  private readonly getBusPosByRtid: string
  private readonly routeDetailsCache = new TtlCache<string, Route>(
    ROUTE_DETAILS_TTL_MS,
  )
  private readonly routeIdCache = new TtlCache<string, string>(ROUTE_ID_TTL_MS)

  constructor() {
    const BUS_API_KEY = process.env.BUS_API_KEY
    const API_NODE_URL =
      'http://apis.data.go.kr/1613000/BusRouteInfoInqireService' // json
    const SEOUL_NODE_URL = 'http://ws.bus.go.kr/api/rest/busRouteInfo'
    const SEOUL_BUS_STOP_URL = 'http://ws.bus.go.kr/api/rest/buspos'

    //TagoAPI
    this.nodeIdByroutnm = `${API_NODE_URL}/getRouteNoList?serviceKey=${BUS_API_KEY}`
    this.getRoute = `${API_NODE_URL}/getRouteAcctoThrghSttnList?serviceKey=${BUS_API_KEY}`
    this.getStartEndNode = `${API_NODE_URL}/getRouteInfoIem?serviceKey=${BUS_API_KEY}`
    // SeoulBusAPI
    this.getSeoulIdByRoute = `${SEOUL_NODE_URL}/getBusRouteList?serviceKey=${BUS_API_KEY}`
    this.getSeoulRoute = `${SEOUL_NODE_URL}/getStaionByRoute?serviceKey=${BUS_API_KEY}`
    this.getSeoulStartEndNode = `${SEOUL_NODE_URL}/getRouteInfo?serviceKey=${BUS_API_KEY}`
    // SeoulBusStopAPI (노선 전체 차량 위치를 한 번에 반환 - 차량별 개별 조회 대신 이 엔드포인트로 배치 조회한다)
    this.getBusPosByRtid = `${SEOUL_BUS_STOP_URL}/getBusPosByRtid?serviceKey=${BUS_API_KEY}`
  }

  async getRouteIdByRouteNo(
    routeNo: string,
    cityCode: string,
  ): Promise<RouteItem[]> {
    const url = `${this.nodeIdByroutnm}&pageNo=1&numOfRows=10&_type=json&cityCode=${cityCode}&routeNo=${routeNo}`
    try {
      const response = await externalHttpClient.get(url)
      const items = response.data.response?.body?.items?.item

      if (!items) {
        throw new HttpException(
          'No items found in the response.',
          HttpStatus.NOT_FOUND,
        )
      }

      const itemsArray = Array.isArray(items) ? items : [items]

      const filteredItems = itemsArray.filter(
        (item) => item.routeno.toString() === routeNo,
      )

      return filteredItems
    } catch (error) {
      console.error('Error fetching route data:', error)
      throw new HttpException(
        'Failed to fetch route data.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }

  async getRouteByRouteId(
    routeId: string,
    cityCode: string,
  ): Promise<RouteDetail[]> {
    try {
      // 1. api의 총 데이터 수를 받아온다
      const urlCount = `${this.getRoute}&pageNo=1&numOfRows=0&_type=json&cityCode=${cityCode}&routeId=${routeId}`
      const responseCount = await externalHttpClient.get(urlCount)
      const totalCount = responseCount.data.response.body.totalCount

      // 2: 알맞는 전체 값으로 데이터를 불러온다
      const url = `${this.getRoute}&pageNo=1&numOfRows=${totalCount}&_type=json&cityCode=${cityCode}&routeId=${routeId}`
      const response = await externalHttpClient.get(url)

      // 3. 정류장의 이름을 하나로 모아서 경로 전체의 정보를 만든다.
      const route: RouteDetail[] = response.data.response.body.items.item.map(
        (item) => ({
          nodenm: item.nodenm,
        }),
      )

      return route
    } catch (error) {
      console.error('Error fetching route by route ID:', error)
      throw new HttpException(
        'Failed to fetch route by route ID.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }

  async getRouteIdSeoul(routeNo: string): Promise<string> {
    return this.routeIdCache.getOrFetch(routeNo, () =>
      this.fetchRouteIdSeoul(routeNo),
    )
  }

  /** 노선번호 → 노선ID 변환은 결과가 거의 고정값이라 캐싱한다 (위치 폴링마다 재호출되므로 효과가 크다). */
  private async fetchRouteIdSeoul(routeNo: string): Promise<string> {
    try {
      const url = `${this.getSeoulIdByRoute}&strSrch=${routeNo}`
      externalApiCallCounter.increment('getBusRouteList')
      const response = await externalHttpClient.get(url)
      const parsedData = await xml2js.parseStringPromise(response.data)
      const result = parsedData?.ServiceResult

      assertSeoulApiSuccess(
        {
          headerCd: result?.msgHeader?.[0]?.headerCd?.[0],
          headerMsg: result?.msgHeader?.[0]?.headerMsg?.[0],
        },
        'getRouteIdSeoul',
      )

      const items: any[] = result?.msgBody?.[0]?.itemList ?? []

      // 검색 API는 부분 일치도 함께 반환하므로(예: "140" 검색 시 1140, 1403 등도 포함),
      // 노선번호가 정확히 일치하는 항목만 사용한다. 첫 번째 결과를 무조건 신뢰하면
      // 엉뚱한 노선의 위치 정보를 가져오게 된다.
      const exactMatch = items.find(
        (item) => item.busRouteAbrv?.[0] === routeNo,
      )

      if (!exactMatch) {
        throw new HttpException(
          `getRouteIdSeoul: "${routeNo}"와 정확히 일치하는 노선을 찾지 못했습니다.`,
          HttpStatus.NOT_FOUND,
        )
      }

      return exactMatch.busRouteId[0].toString()
    } catch (error) {
      if (error instanceof HttpException) {
        throw error
      }
      console.error('Error fetching Seoul route ID:', error)
      throw new HttpException(
        'Failed to fetch Seoul route ID.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }

  async getSeoulRouteById(routeId: string): Promise<RouteDetail[]> {
    try {
      const url = `${this.getSeoulRoute}&busRouteId=${routeId}`
      externalApiCallCounter.increment('getStaionByRoute')
      const response = await externalHttpClient.get(url)
      const parsedData = await xml2js.parseStringPromise(response.data)
      const result = parsedData?.ServiceResult

      assertSeoulApiSuccess(
        {
          headerCd: result?.msgHeader?.[0]?.headerCd?.[0],
          headerMsg: result?.msgHeader?.[0]?.headerMsg?.[0],
        },
        'getSeoulRouteById',
      )

      const items: any[] = result?.msgBody?.[0]?.itemList ?? []
      return items.map((item) => ({
        nodenm: item.stationNm[0],
        stationId: item.station[0],
      }))
    } catch (error) {
      if (error instanceof HttpException) {
        throw error
      }
      console.error('Error fetching Seoul route by ID:', error)
      throw new HttpException(
        'Failed to fetch Seoul route by ID.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }

  async getRouteDetails(routeNo: string, cityCode: string): Promise<Route> {
    const cacheKey = `${cityCode}:${routeNo}`
    return this.routeDetailsCache.getOrFetch(cacheKey, () =>
      this.fetchRouteDetails(routeNo, cityCode),
    )
  }

  /**
   * 노선의 정류장 목록은 여러 버스가 같은 노선을 공유하는 경우가 많아 캐싱 효과가 크다.
   * 실제 외부 API 호출은 이 메서드에서만 하고, getRouteDetails가 캐시를 관리한다.
   */
  private async fetchRouteDetails(
    routeNo: string,
    cityCode: string,
  ): Promise<Route> {
    try {
      if (cityCode === '21') {
        const routeId = await this.getRouteIdSeoul(routeNo)
        const stopByRoute = await this.getSeoulRouteById(routeId)
        return { routeNo: routeNo, stops: stopByRoute }
      }

      const busInfo = await this.getRouteIdByRouteNo(routeNo, cityCode)
      const stopByRoute = await this.getRouteByRouteId(
        busInfo[0].routeid,
        cityCode,
      )

      return { routeNo: routeNo, stops: stopByRoute }
    } catch (error) {
      if (error instanceof HttpException) {
        throw error
      }
      console.error('Error fetching route details:', error)
      throw new HttpException(
        'Failed to fetch route details.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }

  async getStartEndNodeByRouteNo(
    routeNo: string,
    cityCode: string,
  ): Promise<StartEndNode> {
    try {
      // 서울일 때
      if (cityCode === '21') {
        const routeId = await this.getRouteIdSeoul(routeNo)
        const url = `${this.getSeoulStartEndNode}&busRouteId=${routeId}`

        const response = await externalHttpClient.get(url)
        const data = response.data

        const startnodenm = data.ServiceResult.msgBody.itemList[0].stStationNm
        const endnodenm = data.ServiceResult.msgBody.itemList[0].edStationNm

        return {
          startnodenm,
          endnodenm,
        }
      }

      // 나머지 경우
      const routeInfo = await this.getRouteIdByRouteNo(routeNo, cityCode)
      const routeId = routeInfo[0].routeid
      const url = `${this.getStartEndNode}&_type=json&cityCode=${cityCode}&routeId=${routeId}`

      // JSON 응답 처리
      const response = await externalHttpClient.get(url)
      const items = response.data.response.body.items.item

      let startnodenm, endnodenm

      // 아이템이 배열인지 객체인지 판단하여 처리
      if (Array.isArray(items)) {
        // 배열일 때 첫 번째 아이템 사용
        startnodenm = items[0].startnodenm
        endnodenm = items[0].endnodenm
      } else {
        // 객체일 때 직접 속성에 접근
        startnodenm = items.startnodenm
        endnodenm = items.endnodenm
      }

      return {
        startnodenm,
        endnodenm,
      }
    } catch (error) {
      console.error('Error fetching start and end node details:', error)
      throw new HttpException(
        'Failed to fetch start and end node details.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }

  /**
   * 노선에 속한 "모든" 차량의 위치를 한 번에 반환한다. 차량별로 개별 조회(vehId 단위)하는 대신
   * 노선 단위(busRouteId 단위)로 한 번만 호출해, 같은 노선을 여러 대가 운행 중이어도
   * 외부 API 호출은 노선당 1회로 끝난다.
   */
  async getRouteVehiclePositions(
    routeno: string,
  ): Promise<RouteVehiclePosition[]> {
    try {
      const routeId = await this.getRouteIdSeoul(routeno)
      const url = `${this.getBusPosByRtid}&busRouteId=${routeId}&resultType=json`
      externalApiCallCounter.increment('getBusPosByRtid')
      const response = await externalHttpClient.get(url)
      assertSeoulApiSuccess(
        response.data?.msgHeader,
        'getRouteVehiclePositions',
      )

      const items = response.data.msgBody.itemList ?? []
      return items.map((item) => ({
        vehicleno: item.plainNo,
        currentStationId: item.lastStnId,
        futureStationId: item.nextStId,
        stopFlag: item.stopFlag,
      }))
    } catch (error) {
      if (error instanceof HttpException) {
        throw error
      }
      console.error('Error fetching route vehicle positions:', error)
      throw new HttpException(
        'Failed to fetch route vehicle positions.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }
}
