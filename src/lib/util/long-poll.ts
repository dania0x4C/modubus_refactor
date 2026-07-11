import { EventEmitter } from 'events'

export interface LongPollOptions<T> {
  emitter: EventEmitter
  event: string
  timeoutMs: number
  pollIntervalMs: number
  initial: T
  fetchSnapshot: () => Promise<T>
  hasChanged: (previous: T, current: T) => boolean
}

/**
 * 롱폴링 대기 유틸: emitter가 event를 발생시키거나, 주기적으로 fetchSnapshot을 호출해
 * 변경을 감지하면 즉시 반환하고, 아무 변화가 없어도 timeoutMs가 지나면 현재 값을 반환한다.
 * (요청이 무한정 대기하지 않도록 보장하는 것이 핵심)
 */
export function longPoll<T>(options: LongPollOptions<T>): Promise<T> {
  const {
    emitter,
    event,
    timeoutMs,
    pollIntervalMs,
    initial,
    fetchSnapshot,
    hasChanged,
  } = options

  return new Promise<T>((resolve) => {
    let settled = false
    let pollTimer: NodeJS.Timeout
    const deadline = Date.now() + timeoutMs

    const finish = (result: T): void => {
      if (settled) return
      settled = true
      clearTimeout(pollTimer)
      emitter.off(event, onChanged)
      resolve(result)
    }

    const onChanged = (): void => {
      fetchSnapshot()
        .then(finish)
        .catch(() => finish(initial))
    }
    emitter.once(event, onChanged)

    const poll = async (): Promise<void> => {
      if (settled) return

      const current = await fetchSnapshot().catch(() => initial)
      if (hasChanged(initial, current)) {
        finish(current)
        return
      }
      if (Date.now() >= deadline) {
        finish(current)
        return
      }
      pollTimer = setTimeout(poll, pollIntervalMs)
    }
    pollTimer = setTimeout(poll, pollIntervalMs)
  })
}
