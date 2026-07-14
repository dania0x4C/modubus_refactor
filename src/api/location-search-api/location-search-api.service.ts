import {
  HttpException,
  HttpStatus,
  Injectable,
  NotFoundException,
} from '@nestjs/common'
import { externalHttpClient } from 'src/lib/util/external-http'
import { TtlCache } from 'src/lib/util/ttl-cache'
import { Location } from './Dto/location.dto'

interface Coordinate {
  x: string
  y: string
}

interface NearbyBusStation {
  stationNm: string
  gpsX: number
  gpsY: number
}

const PLACE_SEARCH_TTL_MS = 60 * 60 * 1000 // 주소→좌표 변환 결과는 사실상 고정값이라 길게 캐싱
const NEARBY_STATIONS_TTL_MS = 60 * 1000 // 좌표 근처의 정류장 목록은 자주 안 바뀜

@Injectable()
export class LocationSearchApiService {
  private readonly placeSearchCache = new TtlCache<string, Coordinate | null>(
    PLACE_SEARCH_TTL_MS,
  )
  private readonly nearbyStationsCache = new TtlCache<
    string,
    NearbyBusStation[]
  >(NEARBY_STATIONS_TTL_MS)

  // 주어진 Station 키워드로 장소를 검색하고, 검색된 장소의 상세 정보를 반환
  async searchPlace(Station: string): Promise<Coordinate | null> {
    return this.placeSearchCache.getOrFetch(Station, async () => {
      const REST_API_KEY = process.env.KAKAO_REST_API_KEY // 실제 발급받은 API 키

      const url = 'https://dapi.kakao.com/v2/local/search/address.json'
      const params = {
        analyze_type: 'similar',
        page: 1,
        size: 10,
        query: Station, // query 값을 Station으로 사용
      }

      try {
        const response = await externalHttpClient.get(url, {
          headers: {
            Authorization: `KakaoAK ${REST_API_KEY}`,
          },
          params: params,
        })

        const documents = response.data?.documents
        return documents && documents.length > 0
          ? { x: documents[0].x, y: documents[0].y }
          : null
      } catch (error) {
        console.error('API 요청 실패:', error)
        throw error // 에러를 발생시켜 호출자가 처리할 수 있도록 함
      }
    })
  }

  // 주어진 GPS 좌표(gpsLati, gpsLong)를 기반으로 근처 버스 정류장 정보를 반환
  async getNearbyBusStations(
    gpsLati: number,
    gpsLong: number,
  ): Promise<NearbyBusStation[]> {
    // 좌표를 소수점 4자리(약 11m)로 반올림해 미세하게 다른 좌표도 같은 캐시를 공유하게 한다
    const cacheKey = `${gpsLati.toFixed(4)}:${gpsLong.toFixed(4)}`

    return this.nearbyStationsCache.getOrFetch(cacheKey, async () => {
      const url = `http://ws.bus.go.kr/api/rest/stationinfo/getStationByPos?ServiceKey=${process.env.BUS_API_KEY}&tmX=${gpsLong}&tmY=${gpsLati}&radius=100&resultType=json`

      try {
        const response = await externalHttpClient.get(url)
        const items = response.data?.msgBody?.itemList

        if (!items) {
          return []
        }

        return items.map((item: Record<string, string>) => ({
          stationNm: item.stationNm,
          gpsX: parseFloat(item.gpsX),
          gpsY: parseFloat(item.gpsY),
        }))
      } catch (error) {
        console.error('Error fetching bus station info:', error)
        throw new Error('Failed to fetch bus station info')
      }
    })
  }

  // 주어진 Station 키워드로 장소를 검색하고, 그 장소 근처의 버스 정류장을 찾아서 반환
  async performSearch(Station: string): Promise<Location> {
    try {
      const place = await this.searchPlace(Station)

      if (!place) {
        throw new NotFoundException('No places found for the given location')
      }

      const nearbyStations = await this.getNearbyBusStations(
        parseFloat(place.y),
        parseFloat(place.x),
      )

      if (nearbyStations.length === 0) {
        throw new NotFoundException('No nearby bus stations found')
      }

      const firstStation = nearbyStations[0]

      return {
        nodenm: firstStation.stationNm,
        lat: firstStation.gpsY,
        lon: firstStation.gpsX,
      }
    } catch (error) {
      if (error instanceof HttpException) {
        throw error
      }
      console.error('Unexpected error in performSearch:', error)
      throw new HttpException(
        'An unexpected error occurred during the search.',
        HttpStatus.INTERNAL_SERVER_ERROR,
      )
    }
  }
}
