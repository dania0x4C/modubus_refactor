/**
 * 외부 오픈 API 실제 호출 횟수를 엔드포인트별로 집계한다.
 * 캐싱/배치화 최적화 전후의 실제 호출량을 수치로 비교하기 위한 용도.
 */
class ApiCallCounter {
  private readonly counts = new Map<string, number>()

  increment(endpoint: string): void {
    this.counts.set(endpoint, (this.counts.get(endpoint) ?? 0) + 1)
  }

  snapshot(): Record<string, number> {
    return Object.fromEntries(this.counts)
  }

  total(): number {
    return [...this.counts.values()].reduce((sum, count) => sum + count, 0)
  }

  reset(): void {
    this.counts.clear()
  }
}

export const externalApiCallCounter = new ApiCallCounter()
