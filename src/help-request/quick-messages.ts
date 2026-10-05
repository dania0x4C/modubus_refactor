import { Require } from '@prisma/client'

/**
 * 요청자·도우미가 주고받는 빠른 메시지. 자유 입력 대신 정해진 문구만 허용한다
 * (낯선 사람 간 대화의 안전장치가 갖춰지기 전까지).
 */
export const QUICK_MESSAGES = {
  requester: {
    AT_STOP: '정류장에서 기다리고 있어요',
    AT_SIGN: '정류장 표지판 앞에 있어요',
    NEXT_BUS: '이번 버스는 못 탈 것 같아요',
    THANKS: '고마워요',
  },
  helper: {
    ON_BUS: '지금 그 버스 안에 있어요',
    ARRIVING: '곧 정류장에 도착해요',
    FRONT_DOOR: '앞문 쪽에서 도와드릴게요',
    SEE_YOU: '정류장에 계신 모습이 보여요',
  },
} as const

export type QuickMessageRole = keyof typeof QUICK_MESSAGES

export function quickMessageText(code: string): string | null {
  for (const role of Object.keys(QUICK_MESSAGES) as QuickMessageRole[]) {
    const text = (QUICK_MESSAGES[role] as Record<string, string>)[code]
    if (text) return text
  }
  return null
}

export function isQuickMessageFor(role: QuickMessageRole, code: string): boolean {
  return code in QUICK_MESSAGES[role]
}

/** 도움 요청에 붙일 수 있는 도움 유형 (사용자 기본 요구사항 Require와 같은 값을 쓴다) */
export const HELP_NEEDS = Object.values(Require) as Require[]

export function parseNeeds(raw: string): Require[] {
  return raw
    .split(',')
    .filter((v): v is Require => (HELP_NEEDS as string[]).includes(v))
}
