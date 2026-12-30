import { Check, Copy } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { absoluteTime, bytes, duration, relativeTime } from '@/lib/format'
import { useNow } from '@/lib/use-now'
import { Button, IconButton } from './button'
import { toast } from './toast'

/** Facts about one thing. Rows whose value is empty are left out. */
export function KeyValueList({ items, className }: { items: [label: string, value: ReactNode][]; className?: string }) {
  return (
    <dl className={cn('grid grid-cols-[minmax(6.5rem,9.5rem)_minmax(0,1fr)] gap-x-4 gap-y-2', className)}>
      {items
        .filter(([, value]) => value !== null && value !== undefined && value !== '' && value !== false)
        .map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-ink-3">{label}</dt>
            <dd className="min-w-0 [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
    </dl>
  )
}

/** "5 minutes ago"; the exact time is in the tooltip, or beside it with `full`. */
export function Time({ value, full }: { value: number; full?: boolean }) {
  const { i18n } = useTranslation()
  const now = useNow()
  const exact = absoluteTime(value, i18n.language)
  return (
    <time dateTime={new Date(value * 1000).toISOString()} title={exact}>
      {relativeTime(value, now, i18n.language)}
      {full && <span className="text-ink-3"> ({exact})</span>}
    </time>
  )
}

export function Bytes({ value }: { value: number }) {
  const { i18n } = useTranslation()
  return <span className="whitespace-nowrap tabular-nums">{bytes(value, i18n.language)}</span>
}

export function Duration({ seconds }: { seconds: number }) {
  const { i18n } = useTranslation()
  return <span className="whitespace-nowrap tabular-nums">{duration(seconds, i18n.language)}</span>
}

/** Time since `since`, counting. */
export function Elapsed({ since }: { since: number }) {
  return <Duration seconds={Math.max(0, useNow(1) - since)} />
}

export function CopyButton({ text, label, compact }: { text: string; label?: string; compact?: boolean }) {
  const { t } = useTranslation()
  const [copied, setCopied] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setCopied(false), 2000)
    } catch {
      toast.error(t('common.copyFailed'))
    }
  }
  const Icon = copied ? Check : Copy
  const name = label ?? t('common.copy')
  return (
    <>
      {compact ? (
        <IconButton label={name} onClick={() => void copy()}>
          <Icon className="size-3.5" aria-hidden />
        </IconButton>
      ) : (
        <Button onClick={() => void copy()} icon={<Icon className="size-4" aria-hidden />}>
          {copied ? t('common.copied') : name}
        </Button>
      )}
      <span role="status" className="sr-only">
        {copied ? t('common.copied') : ''}
      </span>
    </>
  )
}

/** Text a person takes elsewhere or reads literally: commands, configuration, logs. */
export function CodeBlock({
  code,
  label,
  copy = true,
  wrap = false,
  className,
}: {
  code: string
  /** What the block contains; also its accessible name. */
  label: string
  copy?: boolean
  wrap?: boolean
  className?: string
}) {
  return (
    <figure className={cn('min-w-0 overflow-hidden rounded-md border border-line bg-sunken', className)}>
      <figcaption className="flex min-h-9 items-center justify-between gap-2 border-b border-line px-3 text-sm text-ink-2">
        <span className="truncate">{label}</span>
        {copy && (
          <span className="-mr-2.5 shrink-0">
            <CopyButton text={code} compact />
          </span>
        )}
      </figcaption>
      <pre
        tabIndex={0}
        role="group"
        aria-label={label}
        className={cn(
          'max-h-96 overflow-auto px-3 py-2.5 font-mono text-sm focus-visible:-outline-offset-2',
          wrap && 'whitespace-pre-wrap [overflow-wrap:anywhere]',
        )}
      >
        {code}
      </pre>
    </figure>
  )
}

/** A machine value inside text or a fact list, with an optional copy button. */
export function Mono({ children, copy }: { children: string; copy?: boolean }) {
  return (
    <span className="inline-flex max-w-full items-center gap-0.5">
      <span className="min-w-0 font-mono text-sm [overflow-wrap:anywhere]">{children}</span>
      {copy && (
        <span className="-my-2 shrink-0">
          <CopyButton text={children} compact />
        </span>
      )}
    </span>
  )
}
