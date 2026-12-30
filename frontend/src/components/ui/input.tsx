import { ChevronDown, Eye, EyeOff } from 'lucide-react'
import { Checkbox as CheckboxPrimitive, Switch as SwitchPrimitive } from 'radix-ui'
import { useState, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

export const controlClass =
  'control-height w-full rounded-md border border-control bg-panel px-2.5 py-1 text-ink pointer-coarse:text-md ' +
  'aria-invalid:border-danger aria-invalid:ring-1 aria-invalid:ring-danger ' +
  'disabled:cursor-not-allowed disabled:border-line disabled:bg-sunken disabled:text-ink-3 ' +
  'focus-visible:outline-offset-0 focus-visible:border-accent'

/** `mono` is for values a machine reads: hosts, paths, fingerprints, commands. */
export function Input({ className, mono, ...props }: ComponentProps<'input'> & { mono?: boolean }) {
  return <input type="text" autoComplete="off" {...props} className={cn(controlClass, mono && 'font-mono', className)} />
}

export function PasswordInput({ className, ...props }: Omit<ComponentProps<'input'>, 'type'>) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(false)
  const Icon = visible ? EyeOff : Eye
  return (
    <span className={cn('relative block', className)}>
      <Input {...props} type={visible ? 'text' : 'password'} className="pr-10 pointer-coarse:pr-12" />
      <button
        type="button"
        aria-pressed={visible}
        aria-label={t('common.showPassword')}
        onClick={() => setVisible(!visible)}
        className="absolute inset-y-0 right-0 flex w-9 items-center justify-center rounded-md text-ink-3 hover:text-ink pointer-coarse:w-11"
      >
        <Icon className="size-4" aria-hidden />
      </button>
    </span>
  )
}

export function Textarea({ className, mono, ...props }: ComponentProps<'textarea'> & { mono?: boolean }) {
  return (
    <textarea
      rows={4}
      spellCheck={!mono}
      {...props}
      className={cn(controlClass, 'block resize-y py-1.5', mono && 'font-mono text-sm', className)}
    />
  )
}

/** The native select: keyboard, touch and screen reader behaviour come with the platform. */
export function Select({ className, children, ...props }: ComponentProps<'select'>) {
  return (
    <span className={cn('relative block', className)}>
      <select {...props} className={cn(controlClass, 'appearance-none truncate pr-8')}>
        {children}
      </select>
      <ChevronDown
        className="pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-ink-3"
        aria-hidden
      />
    </span>
  )
}

interface ToggleProps {
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  label: ReactNode
  hint?: ReactNode
  disabled?: boolean
}

/** A choice inside a form, applied when the form is saved. */
export function Checkbox({ checked, onCheckedChange, label, hint, disabled }: ToggleProps) {
  return (
    <label className={cn('flex items-start gap-2.5 py-1', disabled ? 'text-ink-3' : 'cursor-pointer')}>
      <CheckboxPrimitive.Root
        checked={checked}
        disabled={disabled}
        onCheckedChange={(value) => onCheckedChange(value === true)}
        className="mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-sm border border-control bg-panel text-on-accent disabled:opacity-55 data-[state=checked]:border-accent data-[state=checked]:bg-accent"
      >
        <CheckboxPrimitive.Indicator>
          <svg viewBox="0 0 12 12" className="size-3" aria-hidden="true">
            <path d="m2.5 6.3 2.3 2.3 4.7-5.2" fill="none" stroke="currentColor" strokeWidth="2" />
          </svg>
        </CheckboxPrimitive.Indicator>
      </CheckboxPrimitive.Root>
      <span className="min-w-0">
        {label}
        {hint && <span className="mt-0.5 block text-sm text-ink-3">{hint}</span>}
      </span>
    </label>
  )
}

/** A setting that is on or off. */
export function Switch({ checked, onCheckedChange, label, hint, disabled }: ToggleProps) {
  return (
    <label className={cn('flex items-start gap-3 py-1', disabled ? 'text-ink-3' : 'cursor-pointer')}>
      <SwitchPrimitive.Root
        checked={checked}
        disabled={disabled}
        onCheckedChange={onCheckedChange}
        className="mt-px flex h-5 w-9 shrink-0 items-center rounded-full border border-control bg-sunken p-0.5 transition-colors disabled:opacity-55 data-[state=checked]:border-accent data-[state=checked]:bg-accent"
      >
        <SwitchPrimitive.Thumb className="size-3.5 rounded-full bg-control transition-transform duration-150 data-[state=checked]:translate-x-4 data-[state=checked]:bg-on-accent" />
      </SwitchPrimitive.Root>
      <span className="min-w-0">
        {label}
        {hint && <span className="mt-0.5 block text-sm text-ink-3">{hint}</span>}
      </span>
    </label>
  )
}
