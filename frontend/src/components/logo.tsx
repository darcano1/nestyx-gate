import { cn } from '@/lib/cn'

/**
 * Two posts and a barrier arm: the N of Nestyx. With `closed` the arm drops across the passage,
 * which is what the shell shows while the kill switch is active.
 */
export function Mark({ closed = false, className }: { closed?: boolean; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className={cn('size-6 shrink-0', className)}>
      <path d="M3 3h4.5v18H3zM16.5 3H21v18h-4.5z" />
      <path d={closed ? 'M9 9.75h6v4.5H9z' : 'M9 3l6 12.75V21L9 8.25z'} />
    </svg>
  )
}

export function Logo({ closed, className }: { closed?: boolean; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-2 text-ink', className)}>
      <Mark closed={closed} className={cn('size-5', closed ? 'text-danger' : 'text-accent')} />
      <span className="text-md font-semibold tracking-[-0.01em]">Nestyx Gate</span>
    </span>
  )
}
