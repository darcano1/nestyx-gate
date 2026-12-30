import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { cn } from '@/lib/cn'
import { useMedia } from '@/lib/use-media'

export interface Column<T> {
  id: string
  header: string
  cell: (row: T) => ReactNode
  align?: 'right'
  /** `wide` columns appear from 1280 px, and in the phone layout, where everything stacks anyway. */
  show?: 'wide'
  /** How the phone layout uses the column; without it, a "header: value" line. */
  phone?: 'title' | 'corner' | 'hidden'
  /** Names and times: one line, cut off after 11 rem instead of breaking at a dash. */
  short?: boolean
  className?: string
}

/**
 * A table on wide screens, a list of stacked records below 768 px. Put a RowLink in the first
 * column to make the whole row open its details. `label` names the table for screen readers.
 */
export function DataTable<T>({
  label,
  columns,
  rows,
  rowKey,
}: {
  label: string
  columns: Column<T>[]
  rows: T[]
  rowKey: (row: T) => string
}) {
  const wide = useMedia('(min-width: 768px)')
  if (!wide) {
    const title = columns.filter((column) => column.phone === 'title')
    const corner = columns.filter((column) => column.phone === 'corner')
    const facts = columns.filter((column) => !column.phone)
    return (
      <ul aria-label={label} className="divide-y divide-line border-y border-line">
        {rows.map((row) => (
          <li key={rowKey(row)} className="relative py-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                {title.map((column) => (
                  <div key={column.id}>{column.cell(row)}</div>
                ))}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {corner.map((column) => (
                  <div key={column.id}>{column.cell(row)}</div>
                ))}
              </div>
            </div>
            {facts.length > 0 && (
              <dl className="mt-2 grid grid-cols-[7.5rem_minmax(0,1fr)] gap-x-3 gap-y-1">
                {facts.map((column) => (
                  <div key={column.id} className="contents">
                    <dt className="text-ink-3">{column.header}</dt>
                    <dd className="min-w-0 [overflow-wrap:anywhere]">{column.cell(row)}</dd>
                  </div>
                ))}
              </dl>
            )}
          </li>
        ))}
      </ul>
    )
  }
  const place = (column: Column<T>) =>
    cn(
      'pr-4 first:pl-2 last:pr-2',
      column.align === 'right' && 'text-right',
      column.show === 'wide' && 'hidden xl:table-cell',
      column.className,
    )
  return (
    <table aria-label={label} className="w-full border-collapse">
      <thead>
        <tr className="border-b border-line text-left text-sm text-ink-3">
          {columns.map((column) => (
            <th key={column.id} scope="col" className={cn('py-2 font-normal', place(column))}>
              {column.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={rowKey(row)} className="relative border-b border-line hover:bg-sunken">
            {columns.map((column) => (
              <td key={column.id} className={cn('h-11 py-1.5', place(column))}>
                {column.short ? <div className="max-w-44 truncate">{column.cell(row)}</div> : column.cell(row)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** The link that names a row and covers all of it. Other controls in the row need `RowControl`. */
export function RowLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      to={to}
      className="font-medium after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:rounded-sm focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent"
    >
      {children}
    </Link>
  )
}

export function RowControl({ children }: { children: ReactNode }) {
  return <span className="relative z-10 inline-flex items-center gap-1.5">{children}</span>
}
