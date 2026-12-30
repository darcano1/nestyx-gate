import { DropdownMenu as Menu, Popover as PopoverPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'

/* Never modal: the modal variants inject a <style> tag, which the CSP blocks. */

const surface = 'z-50 animate-in rounded-md bg-panel p-1 shadow-float'
const item =
  'flex min-h-8 items-center gap-2 rounded-sm px-2 py-1 outline-none select-none pointer-coarse:min-h-11 data-[highlighted]:bg-hover data-[disabled]:text-ink-3'

export function Dropdown({
  trigger,
  children,
  align = 'end',
  defaultOpen,
}: {
  trigger: ReactNode
  children: ReactNode
  align?: 'start' | 'end'
  defaultOpen?: boolean
}) {
  return (
    <Menu.Root modal={false} defaultOpen={defaultOpen}>
      <Menu.Trigger asChild>{trigger}</Menu.Trigger>
      <Menu.Portal>
        <Menu.Content align={align} sideOffset={6} collisionPadding={8} className={cn(surface, 'min-w-52')}>
          {children}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  )
}

export function DropdownItem({
  icon,
  danger,
  children,
  ...props
}: ComponentProps<typeof Menu.Item> & { icon?: ReactNode; danger?: boolean }) {
  return (
    <Menu.Item {...props} className={cn(item, danger && 'text-danger')}>
      {icon}
      {children}
    </Menu.Item>
  )
}

export function DropdownLabel({ children }: { children: ReactNode }) {
  return <Menu.Label className="px-2 pt-1.5 pb-1 text-sm text-ink-3">{children}</Menu.Label>
}

export function DropdownSeparator() {
  return <Menu.Separator className="-mx-1 my-1 h-px bg-line" />
}

/** One choice out of a few, applied at once. */
export function DropdownChoice<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: T
  options: { value: T; label: string }[]
  onChange: (value: T) => void
}) {
  return (
    <Menu.RadioGroup value={value} onValueChange={(next) => onChange(next as T)} aria-label={label}>
      <DropdownLabel>{label}</DropdownLabel>
      {options.map((option) => (
        <Menu.RadioItem
          key={option.value}
          value={option.value}
          onSelect={(event) => event.preventDefault()}
          className={cn(item, 'relative pl-7')}
        >
          <Menu.ItemIndicator className="absolute left-2.5">
            <span className="block size-2 rounded-full bg-accent" />
          </Menu.ItemIndicator>
          {option.label}
        </Menu.RadioItem>
      ))}
    </Menu.RadioGroup>
  )
}

export function Popover({
  trigger,
  children,
  label,
  className,
}: {
  trigger: ReactNode
  children: ReactNode
  label: string
  className?: string
}) {
  return (
    <PopoverPrimitive.Root>
      <PopoverPrimitive.Trigger asChild>{trigger}</PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          aria-label={label}
          align="start"
          sideOffset={6}
          collisionPadding={8}
          className={cn(surface, className)}
        >
          {children}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}
