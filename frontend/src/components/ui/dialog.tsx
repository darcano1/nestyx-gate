import { X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useId, useState, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { Button, IconButton } from './button'
import { Field } from './field'
import { Input } from './input'

/*
 * Dialog.Overlay is deliberately not used: it locks scrolling by injecting a <style> tag, which
 * the content security policy blocks. `data-scroll-lock` does the same through index.css.
 */
function Scrim() {
  const [scrollBar] = useState(() => window.innerWidth > document.documentElement.clientWidth)
  return <div data-scroll-lock={scrollBar ? 'gutter' : ''} className="fixed inset-0 z-40 bg-scrim" aria-hidden />
}

/**
 * Gives the focus back to what opened the dialog. Radix only does so for its own Trigger, which
 * dialogs opened by state do not have. The opener is read while rendering, before autoFocus moves it.
 */
function Content(props: ComponentProps<typeof DialogPrimitive.Content>) {
  const [opener] = useState(() => document.activeElement)
  return (
    <DialogPrimitive.Content
      {...props}
      onCloseAutoFocus={(event) => {
        event.preventDefault()
        const target = opener instanceof HTMLElement && opener !== document.body && opener.isConnected ? opener : document.getElementById('main')
        target?.focus({ preventScroll: true })
      }}
    />
  )
}

interface DialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: ReactNode
  description?: ReactNode
  children?: ReactNode
  /** Buttons, right-aligned; the main action last. */
  footer?: ReactNode
  size?: 'md' | 'lg'
}

function Frame({ title, description, children, footer }: Pick<DialogProps, 'title' | 'description' | 'children' | 'footer'>) {
  const { t } = useTranslation()
  return (
    <>
      <div className="flex items-start gap-3 px-5 pt-4 pb-1">
        <div className="min-w-0 flex-1">
          <DialogPrimitive.Title className="pt-1 text-md [overflow-wrap:anywhere]">{title}</DialogPrimitive.Title>
          {description && (
            <DialogPrimitive.Description asChild>
              <div className="mt-1.5 text-ink-2">{description}</div>
            </DialogPrimitive.Description>
          )}
        </div>
        <DialogPrimitive.Close asChild>
          <IconButton label={t('common.close')} className="-mr-2">
            <X className="size-4" aria-hidden />
          </IconButton>
        </DialogPrimitive.Close>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-3">{children}</div>
      {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
    </>
  )
}

/** For a short task that needs an answer. Longer forms get a page, details a SidePanel. */
export function Dialog({ open, onOpenChange, size = 'md', ...frame }: DialogProps) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <Scrim />
        <Content
          {...(frame.description ? {} : { 'aria-describedby': undefined })}
          className={cn(
            'fixed inset-x-3 top-[max(0.75rem,10vh)] z-50 mx-auto flex max-h-[min(44rem,calc(90dvh-0.75rem))] animate-in flex-col rounded-lg bg-panel shadow-float focus:outline-none',
            size === 'lg' ? 'max-w-2xl' : 'max-w-md',
          )}
        >
          <Frame {...frame} />
        </Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

/** Details next to the list they belong to; full width on phones. */
export function SidePanel({ open, onOpenChange, ...frame }: Omit<DialogProps, 'size'>) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <Scrim />
        <Content
          {...(frame.description ? {} : { 'aria-describedby': undefined })}
          className="fixed inset-y-0 right-0 z-50 flex w-full max-w-xl animate-panel flex-col bg-panel shadow-float focus:outline-none"
        >
          <Frame {...frame} />
        </Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

/** Navigation on small screens. */
export function Drawer({
  open,
  onOpenChange,
  title,
  children,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  children: ReactNode
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <Scrim />
        <Content
          aria-describedby={undefined}
          className="fixed inset-y-0 left-0 z-50 flex w-72 max-w-[85vw] animate-drawer flex-col overflow-y-auto bg-chrome shadow-float focus:outline-none"
        >
          <DialogPrimitive.Title className="sr-only">{title}</DialogPrimitive.Title>
          {children}
        </Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

/**
 * Asks before something that cannot be undone. With `typed`, the exact name must be entered.
 * `onConfirm` may return a promise: the dialog stays open until it settles and closes on success.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  action,
  typed,
  children,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: ReactNode
  description?: ReactNode
  /** The verb of the action, the same word the opening button used. */
  action: string
  typed?: string
  children?: ReactNode
  onConfirm: () => unknown
}) {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const formId = useId()
  const change = (next: boolean) => {
    if (busy) return
    setText('')
    onOpenChange(next)
  }
  const confirm = async () => {
    if (busy) return
    setBusy(true)
    try {
      await onConfirm()
      setText('')
      onOpenChange(false)
    } catch {
      // The mutation has already reported the error; stay open so it can be tried again.
    }
    setBusy(false)
  }
  return (
    <Dialog
      open={open}
      onOpenChange={change}
      title={title}
      description={description}
      footer={
        <>
          <Button onClick={() => change(false)}>{t('common.cancel')}</Button>
          <Button
            type="submit"
            form={formId}
            variant="danger"
            busy={busy}
            disabled={typed !== undefined && text.trim() !== typed}
          >
            {action}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          event.stopPropagation()
          void confirm()
        }}
      >
        {children}
        {typed !== undefined && (
          <Field label={t('common.typeToConfirm', { name: typed })}>
            {(props) => (
              <Input
                {...props}
                mono
                autoCapitalize="none"
                spellCheck={false}
                value={text}
                onChange={(event) => setText(event.target.value)}
              />
            )}
          </Field>
        )}
      </form>
    </Dialog>
  )
}
