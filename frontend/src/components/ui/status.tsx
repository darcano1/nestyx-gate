import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** Like railway signals, every state has its own shape, so colour is never the only cue. */
export type Tone = 'ok' | 'idle' | 'progress' | 'warn' | 'danger' | 'pending' | 'unknown'

const TEXT: Record<Tone, string> = {
  ok: 'text-ok',
  idle: 'text-ink-3',
  progress: 'text-accent',
  warn: 'text-warn',
  danger: 'text-danger',
  pending: 'text-warn',
  unknown: 'text-ink-3',
}

export function StatusGlyph({ tone, className }: { tone: Tone; className?: string }) {
  return (
    <svg
      viewBox="0 0 12 12"
      aria-hidden="true"
      className={cn('size-3 shrink-0', TEXT[tone], tone === 'progress' && 'animate-turn', className)}
    >
      {tone === 'ok' && <circle cx="6" cy="6" r="4.5" fill="currentColor" />}
      {tone === 'idle' && <circle cx="6" cy="6" r="3.75" fill="none" stroke="currentColor" strokeWidth="1.5" />}
      {tone === 'progress' && (
        <path d="M6 1.75A4.25 4.25 0 1 1 1.75 6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      )}
      {tone === 'warn' && <path d="M6 1 11.4 10.6H.6Z" fill="currentColor" />}
      {tone === 'danger' && <path d="M6 .4 11.6 6 6 11.6.4 6Z" fill="currentColor" />}
      {tone === 'pending' && (
        <>
          <circle cx="6" cy="6" r="4.25" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <path d="M6 1.75a4.25 4.25 0 0 1 0 8.5Z" fill="currentColor" />
        </>
      )}
      {tone === 'unknown' && (
        <circle cx="6" cy="6" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.2 2" />
      )}
    </svg>
  )
}

/** A state in words with its shape. */
export function Status({ tone, children, className }: { tone: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 whitespace-nowrap', className)}>
      <StatusGlyph tone={tone} />
      <span>{children}</span>
    </span>
  )
}

/** A short attribute: environment, tag, operation. For states use Status. */
export function Badge({
  children,
  tone = 'neutral',
  className,
}: {
  children: ReactNode
  tone?: 'neutral' | 'accent' | 'warn' | 'danger'
  className?: string
}) {
  return (
    <span
      className={cn(
        'inline-flex max-w-full items-center rounded-sm px-1.5 py-px text-sm',
        tone === 'neutral' && 'bg-hover text-ink-2',
        tone === 'accent' && 'bg-accent-soft text-accent',
        tone === 'warn' && 'bg-warn-soft text-warn',
        tone === 'danger' && 'bg-danger-soft text-danger',
        className,
      )}
    >
      <span className="truncate">{children}</span>
    </span>
  )
}

export function Spinner({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className={cn('size-4 shrink-0 animate-turn', className)}>
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2" opacity="0.3" />
      <path d="M8 2a6 6 0 0 1 6 6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}
