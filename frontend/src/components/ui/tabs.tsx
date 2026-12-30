import { Tabs as TabsPrimitive } from 'radix-ui'
import type { ReactNode } from 'react'
import { NavLink } from 'react-router'
import { cn } from '@/lib/cn'

const tab =
  'inline-flex min-h-9 items-center gap-1.5 border-b-2 px-0.5 whitespace-nowrap hover:text-ink pointer-coarse:min-h-11 focus-visible:-outline-offset-2'
const bar = 'flex gap-5 overflow-x-auto shadow-[inset_0_-1px_var(--line)] [scrollbar-width:none]'

/** Views inside one page or dialog. */
export function Tabs({
  label,
  tabs,
  value,
  onChange,
}: {
  label: string
  tabs: { id: string; label: ReactNode; content: ReactNode }[]
  value?: string
  onChange?: (id: string) => void
}) {
  return (
    <TabsPrimitive.Root
      value={value}
      onValueChange={onChange}
      defaultValue={value === undefined ? tabs[0]?.id : undefined}
    >
      <TabsPrimitive.List aria-label={label} className={bar}>
        {tabs.map(({ id, label: text }) => (
          <TabsPrimitive.Trigger
            key={id}
            value={id}
            className={cn(
              tab,
              'border-transparent text-ink-2 data-[state=active]:border-accent data-[state=active]:font-medium data-[state=active]:text-ink',
            )}
          >
            {text}
          </TabsPrimitive.Trigger>
        ))}
      </TabsPrimitive.List>
      {tabs.map(({ id, content }) => (
        <TabsPrimitive.Content key={id} value={id} className="pt-4">
          {content}
        </TabsPrimitive.Content>
      ))}
    </TabsPrimitive.Root>
  )
}

/** Tabs that are pages of their own, so they can be linked to. */
export function LinkTabs({ label, tabs }: { label: string; tabs: { to: string; label: ReactNode; end?: boolean }[] }) {
  return (
    <nav aria-label={label} className={cn(bar, 'mb-4')}>
      {tabs.map(({ to, label: text, end }) => (
        <NavLink
          key={to}
          to={to}
          end={end}
          className={({ isActive }) =>
            cn(tab, isActive ? 'border-accent font-medium text-ink' : 'border-transparent text-ink-2')
          }
        >
          {text}
        </NavLink>
      ))}
    </nav>
  )
}
