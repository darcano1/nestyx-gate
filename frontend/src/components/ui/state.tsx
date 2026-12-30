import type { UseQueryResult } from '@tanstack/react-query'
import { RotateCw } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { Button } from './button'
import { Notice } from './notice'

export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden className={cn('block h-4 rounded-sm bg-hover', className)} />
}

/** The outline of a list while it loads. */
export function ListSkeleton({ rows = 4 }: { rows?: number }) {
  const { t } = useTranslation()
  return (
    <div role="status" className="border-y border-line">
      <span className="sr-only">{t('common.loading')}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="flex h-11 items-center gap-6 border-b border-line px-2 last:border-b-0">
          <Skeleton className="w-40 max-w-1/3" />
          <Skeleton className="w-56 max-w-1/3" />
          <Skeleton className="ml-auto w-20" />
        </div>
      ))}
    </div>
  )
}

/** Nothing here yet: say what belongs here and offer the first step. */
export function EmptyState({ title, children, action }: { title: ReactNode; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="border-y border-line px-2 py-10">
      <h2 className="text-md">{title}</h2>
      {children && <div className="mt-1 max-w-prose text-ink-2">{children}</div>}
      {action && <div className="mt-4 flex flex-wrap gap-2">{action}</div>}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  const { t } = useTranslation()
  return (
    <div role="alert">
      <Notice
        tone="danger"
        title={t('common.loadFailed')}
        action={
          onRetry && (
            <Button onClick={onRetry} icon={<RotateCw className="size-4" aria-hidden />}>
              {t('common.retry')}
            </Button>
          )
        }
      >
        {error.message}
      </Notice>
    </div>
  )
}

/** Loading, error and content of a query in one place. Old data stays visible while reloading. */
export function QueryView<T>({
  query,
  skeleton,
  children,
}: {
  query: UseQueryResult<T>
  skeleton?: ReactNode
  children: (data: T) => ReactNode
}) {
  if (query.data !== undefined) return children(query.data)
  if (query.error) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  return skeleton ?? <ListSkeleton />
}
