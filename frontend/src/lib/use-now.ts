import { useSyncExternalStore } from 'react'

/** One clock for the whole page, so a list of times does not start a timer per row. */
const listeners = new Map<number, { subscribers: Set<() => void>; timer: ReturnType<typeof setInterval> }>()
const seconds = () => Math.floor(Date.now() / 1000)

function subscribe(interval: number) {
  return (listener: () => void) => {
    let entry = listeners.get(interval)
    if (!entry) {
      const subscribers = new Set<() => void>()
      entry = { subscribers, timer: setInterval(() => subscribers.forEach((notify) => notify()), interval * 1000) }
      listeners.set(interval, entry)
    }
    const current = entry
    current.subscribers.add(listener)
    return () => {
      current.subscribers.delete(listener)
      if (current.subscribers.size === 0) {
        clearInterval(current.timer)
        listeners.delete(interval)
      }
    }
  }
}
const every: Record<1 | 15, (listener: () => void) => () => void> = { 1: subscribe(1), 15: subscribe(15) }

/** The current time in seconds, refreshed every second (countdowns) or every 15 (relative times). */
export function useNow(interval: 1 | 15 = 15): number {
  return useSyncExternalStore(every[interval], () => Math.floor(seconds() / interval) * interval)
}
