import { CircleAlert, Info, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

const TONES = {
  info: ['bg-sunken text-ink', 'text-ink-3', Info],
  warn: ['bg-warn-soft text-ink', 'text-warn', TriangleAlert],
  danger: ['bg-danger-soft text-ink', 'text-danger', CircleAlert],
} as const

/** A message that belongs to a place on the page. For results of an action use `toast`. */
export function Notice({
  tone = 'info',
  title,
  children,
  action,
  className,
}: {
  tone?: keyof typeof TONES
  title?: ReactNode
  children?: ReactNode
  action?: ReactNode
  className?: string
}) {
  const [surface, iconColor, Icon] = TONES[tone]
  return (
    <div className={cn('flex flex-wrap items-start gap-x-4 gap-y-2 rounded-md px-3 py-2.5', surface, className)}>
      <div className="flex min-w-0 flex-1 basis-64 gap-2.5">
        <Icon className={cn('mt-0.5 size-4 shrink-0', iconColor)} aria-hidden />
        <div className="min-w-0 [overflow-wrap:anywhere]">
          {title && <p className="font-semibold">{title}</p>}
          {children && <div className={cn(Boolean(title) && 'mt-0.5 text-ink-2')}>{children}</div>}
        </div>
      </div>
      {action}
    </div>
  )
}
