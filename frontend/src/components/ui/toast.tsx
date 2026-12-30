import { X } from 'lucide-react'
import { Toast as ToastPrimitive } from 'radix-ui'
import { useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { IconButton } from './button'
import { StatusGlyph } from './status'

interface Item {
  id: number
  tone: 'ok' | 'danger'
  text: string
}

let items: Item[] = []
let next = 1
const listeners = new Set<() => void>()
const update = (value: Item[]) => {
  items = value
  listeners.forEach((notify) => notify())
}
const add = (tone: Item['tone'], text: string) => update([...items.slice(-2), { id: next++, tone, text }])

/** Results of an action. Errors stay until they are dismissed. */
export const toast = {
  success: (text: string) => add('ok', text),
  /** Accepts whatever a promise rejected with; a cancelled password prompt is not an error. */
  error: (error: unknown) => {
    if (error instanceof ApiError && ['confirmation_cancelled', 'not_authenticated'].includes(error.code)) return
    add('danger', typeof error === 'string' ? error : error instanceof Error ? error.message : String(error))
  },
}

export function Toaster() {
  const { t } = useTranslation()
  const shown = useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => items,
  )
  return (
    <ToastPrimitive.Provider label={t('common.notifications')} swipeDirection="right">
      {shown.map((item) => (
        <ToastPrimitive.Root
          key={item.id}
          type={item.tone === 'danger' ? 'foreground' : 'background'}
          duration={item.tone === 'danger' ? Infinity : 5000}
          onOpenChange={(open) => {
            if (!open) update(items.filter((other) => other.id !== item.id))
          }}
          className="flex animate-in items-start gap-2.5 rounded-md bg-panel py-1.5 pr-1.5 pl-3.5 shadow-float"
        >
          <StatusGlyph tone={item.tone} className="mt-2.5" />
          <ToastPrimitive.Description className="min-w-0 flex-1 py-1.5 [overflow-wrap:anywhere]">
            {item.text}
          </ToastPrimitive.Description>
          <ToastPrimitive.Close asChild>
            <IconButton label={t('common.dismiss')}>
              <X className="size-4" aria-hidden />
            </IconButton>
          </ToastPrimitive.Close>
        </ToastPrimitive.Root>
      ))}
      <ToastPrimitive.Viewport className="fixed right-3 bottom-3 z-60 flex w-[min(24rem,calc(100vw-1.5rem))] flex-col gap-2 outline-none" />
    </ToastPrimitive.Provider>
  )
}
