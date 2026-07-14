/** 짧은 시간 동안 값을 재사용해 동일 요청이 외부 API를 반복 호출하지 않도록 하는 범용 TTL 캐시. */
export class TtlCache<K, V> {
  private readonly store = new Map<K, { value: V; expiresAt: number }>()
  private readonly inFlight = new Map<K, Promise<V>>()

  constructor(private readonly ttlMs: number) {}

  get(key: K): V | undefined {
    const entry = this.store.get(key)
    if (!entry) return undefined

    if (entry.expiresAt <= Date.now()) {
      this.store.delete(key)
      return undefined
    }

    return entry.value
  }

  set(key: K, value: V): void {
    this.store.set(key, { value, expiresAt: Date.now() + this.ttlMs })
  }

  /**
   * 캐시에 값이 있으면 그대로 반환하고, 없으면 fetcher를 호출해 채운다.
   * 동시에 여러 호출이 같은 키를 요청해도(캐시 스탬피드) fetcher는 단 한 번만 실행되도록
   * 진행 중인 요청(in-flight)을 공유한다.
   */
  async getOrFetch(key: K, fetcher: () => Promise<V>): Promise<V> {
    const cached = this.get(key)
    if (cached !== undefined) return cached

    const pending = this.inFlight.get(key)
    if (pending) return pending

    const promise = fetcher()
      .then((value) => {
        this.set(key, value)
        return value
      })
      .finally(() => {
        this.inFlight.delete(key)
      })

    this.inFlight.set(key, promise)
    return promise
  }
}
