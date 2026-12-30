import { ChevronDown, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { ControlProps } from './field'
import { Checkbox, controlClass, Input } from './input'
import { Popover } from './menu'

/** Several choices from a known list; a filter appears once the list is long. */
export function MultiSelect({
  id,
  'aria-describedby': describedBy,
  'aria-invalid': invalid,
  options,
  value,
  onChange,
  placeholder,
}: ControlProps & {
  options: { id: string; name: string }[]
  value: string[]
  onChange: (value: string[]) => void
  placeholder: string
}) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState('')
  const chosen = options.filter((option) => value.includes(option.id))
  const shown = options.filter((option) => option.name.toLowerCase().includes(filter.trim().toLowerCase()))
  return (
    <Popover
      label={placeholder}
      className="max-h-80 w-72 overflow-y-auto p-2"
      trigger={
        <button
          type="button"
          id={id}
          aria-describedby={describedBy}
          className={cn(controlClass, 'flex items-center justify-between gap-2 text-left', invalid && 'border-danger')}
        >
          <span className={cn('truncate', !chosen.length && 'text-ink-3')}>
            {chosen.map((option) => option.name).join(', ') || placeholder}
          </span>
          <ChevronDown className="size-4 shrink-0 text-ink-3" aria-hidden />
        </button>
      }
    >
      {options.length > 8 && (
        <Input
          type="search"
          className="mb-2"
          aria-label={t('common.search')}
          placeholder={t('common.search')}
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      )}
      {shown.map((option) => (
        <Checkbox
          key={option.id}
          label={option.name}
          checked={value.includes(option.id)}
          onCheckedChange={(checked) =>
            onChange(checked ? [...value, option.id] : value.filter((other) => other !== option.id))
          }
        />
      ))}
      {!shown.length && <p className="px-1 py-2 text-ink-3">{t('common.noMatches')}</p>}
    </Popover>
  )
}

/** Free short values such as tags or addresses: Enter, comma or leaving the field adds one. */
export function TagInput({
  value,
  onChange,
  mono,
  ...props
}: ControlProps & { value: string[]; onChange: (value: string[]) => void; mono?: boolean }) {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const add = (raw: string) => {
    const added = raw.split(/[\s,]+/).filter((part) => part && !value.includes(part))
    if (added.length) onChange([...value, ...new Set(added)])
    setText('')
  }
  return (
    <div
      className={cn(
        controlClass,
        'flex flex-wrap items-center gap-1 px-1.5 focus-within:border-accent focus-within:outline-2 focus-within:outline-accent',
        props['aria-invalid'] && 'border-danger',
        mono && 'font-mono',
      )}
    >
      {value.map((tag) => (
        <span key={tag} className="inline-flex max-w-full items-center rounded-sm bg-hover pl-1.5">
          <span className="truncate">{tag}</span>
          <button
            type="button"
            aria-label={t('common.removeItem', { name: tag })}
            onClick={() => onChange(value.filter((other) => other !== tag))}
            className="flex size-6 items-center justify-center rounded-sm text-ink-3 hover:text-ink"
          >
            <X className="size-3" aria-hidden />
          </button>
        </span>
      ))}
      <input
        {...props}
        autoComplete="off"
        autoCapitalize="none"
        className="min-w-24 flex-1 bg-transparent px-1 py-0.5 outline-none"
        value={text}
        onChange={(event) => {
          if (/[\s,]$/.test(event.target.value)) add(event.target.value)
          else setText(event.target.value)
        }}
        onBlur={() => add(text)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && text) {
            event.preventDefault()
            add(text)
          } else if (event.key === 'Backspace' && !text) {
            onChange(value.slice(0, -1))
          }
        }}
      />
    </div>
  )
}
