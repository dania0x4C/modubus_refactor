import { HttpException, HttpStatus } from '@nestjs/common'

export interface SeoulApiHeader {
  headerCd?: string
  headerMsg?: string
}

/**
 * 서울 버스 정보 API는 서비스키 만료/요청 오류가 나도 HTTP 200을 주고
 * msgHeader.headerCd(0이 아니면 실패)로만 성공 여부를 알려준다.
 * 이 체크 없이 바로 msgBody에 접근하면 실제 원인이 "Cannot read property of undefined"
 * 같은 엉뚱한 에러로 감춰져 디버깅이 어려워지므로, 응답 경계에서 반드시 먼저 확인한다.
 */
export function assertSeoulApiSuccess(
  header: SeoulApiHeader | undefined,
  context: string,
): void {
  if (!header || header.headerCd !== '0') {
    throw new HttpException(
      `${context}: 서울 버스 API 응답 오류 (code=${
        header?.headerCd ?? 'NO_HEADER'
      }, msg=${header?.headerMsg ?? '응답 형식이 예상과 다릅니다'})`,
      HttpStatus.BAD_GATEWAY,
    )
  }
}

/** xml2js(explicitArray 기본값) 결과에서 배열로 감싸진 단일 텍스트 값을 꺼낸다. */
export function firstXmlValue<T = string>(
  value: T[] | undefined,
): T | undefined {
  return value?.[0]
}
