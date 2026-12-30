import { ChevronLeft } from 'lucide-react'
import { useEffect, type ReactNode } from 'react'
import { Link } from 'react-router'

/** Title, one line of context and the actions of a page; also sets the document title. */
export function PageHeader({
  title,
  description,
  meta,
  actions,
  back,
}: {
  title: string
  description?: ReactNode
  /** State of the thing the page is about, next to the title. */
  meta?: ReactNode
  actions?: ReactNode
  back?: { to: string; label: string }
}) {
  useEffect(() => {
    document.title = `${title} – Nestyx Gate`
  }, [title])
  return (
    <header className="mb-6">
      {back && (
        <Link to={back.to} className="mb-1 -ml-1 inline-flex min-h-6 items-center gap-0.5 text-ink-2 hover:text-ink">
          <ChevronLeft className="size-4" aria-hidden />
          {back.label}
        </Link>
      )}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
            <h1 className="text-xl [overflow-wrap:anywhere]">{title}</h1>
            {meta}
          </div>
          {description && <p className="mt-1 max-w-prose text-ink-2">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </header>
  )
}

/** A titled part of a page, separated by space and a rule rather than a box. */
export function Section({ title, actions, children }: { title: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="mb-8">
      <div className="mb-2 flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h2 className="text-md">{title}</h2>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  )
}

/** Main column plus a narrower one with facts, stacked below 1280 px. */
export function Split({ main, aside }: { main: ReactNode; aside: ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-x-12 xl:grid-cols-[minmax(0,1fr)_24rem]">
      <div className="min-w-0">{main}</div>
      <div className="min-w-0">{aside}</div>
    </div>
  )
}
