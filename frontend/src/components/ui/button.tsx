import { Slot } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Spinner } from './status'

const VARIANTS = {
  primary: 'bg-accent text-on-accent hover:bg-accent-hover',
  secondary: 'border border-control bg-panel text-ink hover:bg-hover',
  quiet: 'text-ink-2 hover:bg-hover hover:text-ink',
  danger: 'bg-danger-fill text-white hover:bg-danger-fill-hover',
  'danger-outline': 'border border-danger bg-panel text-danger hover:bg-danger-soft',
}

export interface ButtonProps extends ComponentProps<'button'> {
  /** One primary per view. `danger` only for the final click of a destructive action. */
  variant?: keyof typeof VARIANTS
  size?: 'md' | 'lg'
  icon?: ReactNode
  /** Shows a spinner and blocks repeated clicks while keeping focus on the button. */
  busy?: boolean
  /** Renders the child (a Link, an <a>) with the look of a button. */
  asChild?: boolean
}

export function Button({
  variant = 'secondary',
  size = 'md',
  icon,
  busy = false,
  asChild = false,
  className,
  children,
  onClick,
  type,
  ...props
}: ButtonProps) {
  const Component = asChild ? Slot.Root : 'button'
  return (
    <Component
      {...props}
      type={asChild ? undefined : (type ?? 'button')}
      aria-busy={busy || undefined}
      aria-disabled={busy || undefined}
      onClick={
        busy
          ? (event) => {
              event.preventDefault()
            }
          : onClick
      }
      className={cn(
        'control-height inline-flex shrink-0 items-center justify-center gap-2 rounded-md font-medium whitespace-nowrap transition-colors duration-100',
        'disabled:cursor-not-allowed disabled:opacity-55 aria-busy:cursor-progress',
        size === 'lg' ? 'px-4 py-2' : 'px-3 py-1',
        VARIANTS[variant],
        className,
      )}
    >
      {busy ? <Spinner /> : icon}
      <Slot.Slottable>{children}</Slot.Slottable>
    </Component>
  )
}

/** A square button that shows only an icon; `label` is its accessible name and tooltip. */
export function IconButton({
  label,
  className,
  variant = 'quiet',
  children,
  ...props
}: Omit<ButtonProps, 'icon' | 'busy' | 'asChild' | 'size'> & { label: string }) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      {...props}
      className={cn(
        'control-height inline-flex w-8 shrink-0 items-center justify-center rounded-md transition-colors duration-100 pointer-coarse:w-11',
        'disabled:cursor-not-allowed disabled:opacity-55',
        VARIANTS[variant],
        className,
      )}
    >
      {children}
    </button>
  )
}
