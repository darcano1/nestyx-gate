/** Formatters. They take the active language so the caller re-renders when it changes. */

const cache = new Map<string, unknown>()
function memo<T>(key: string, create: () => T): T {
  if (!cache.has(key)) cache.set(key, create())
  return cache.get(key) as T
}

const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 31_536_000],
  ['month', 2_592_000],
  ['day', 86_400],
  ['hour', 3600],
  ['minute', 60],
]

/** Seconds since the epoch, as the API sends them, to "5 minutes ago". */
export function relativeTime(seconds: number, now: number, language: string): string {
  const format = memo(`r${language}`, () => new Intl.RelativeTimeFormat(language, { numeric: 'auto' }))
  const difference = seconds - now
  for (const [unit, size] of STEPS) {
    if (Math.abs(difference) >= size) return format.format(Math.trunc(difference / size), unit)
  }
  return format.format(0, 'second')
}

export function absoluteTime(seconds: number, language: string): string {
  return memo(
    `a${language}`,
    () => new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeStyle: 'medium' }),
  ).format(seconds * 1000)
}

/** A length of time, two units at most: "2 h 5 min". */
export function duration(seconds: number, language: string): string {
  const total = Math.max(0, Math.round(seconds))
  const parts: [string, number][] = [
    ['day', Math.floor(total / 86_400)],
    ['hour', Math.floor((total % 86_400) / 3600)],
    ['minute', Math.floor((total % 3600) / 60)],
    ['second', total % 60],
  ]
  const first = parts.findIndex(([, value]) => value > 0)
  const shown = first === -1 ? parts.slice(3) : parts.slice(first, first + 2).filter(([, value]) => value > 0)
  return shown
    .map(([unit, value]) =>
      memo(
        `d${language}${unit}`,
        () => new Intl.NumberFormat(language, { style: 'unit', unit, unitDisplay: 'short' }),
      ).format(value),
    )
    .join(' ')
}

/** Binary units, as network and file tools count them. */
export function bytes(value: number, language: string): string {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  const power = value < 1 ? 0 : Math.min(units.length - 1, Math.floor(Math.log2(value) / 10))
  const scaled = value / 1024 ** power
  const digits = power === 0 || scaled >= 100 ? 0 : 1
  return `${scaled.toLocaleString(language, { maximumFractionDigits: digits })} ${units[power] ?? 'B'}`
}
