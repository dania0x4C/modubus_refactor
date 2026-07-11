import axios from 'axios'

const EXTERNAL_API_TIMEOUT_MS = 5_000

/**
 * 외부 공공/지도 API 호출용 공용 axios 인스턴스.
 * 타임아웃이 없으면 외부 API 장애 시 롱폴링 요청이 응답 없이 무한정 걸릴 수 있어 반드시 지정한다.
 */
export const externalHttpClient = axios.create({
  timeout: EXTERNAL_API_TIMEOUT_MS,
})
