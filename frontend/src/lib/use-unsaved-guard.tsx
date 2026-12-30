import { useCallback, useEffect, useRef, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useBlocker } from 'react-router'
import { ConfirmDialog } from '@/components/ui/dialog'

/** Asks before a page with unsaved input is left. Render `dialog`; call `release` before leaving on purpose. */
export function useUnsavedGuard(dirty: boolean): { dialog: ReactNode; release: () => void } {
  const { t } = useTranslation()
  const released = useRef(false)
  const blocker = useBlocker(
    useCallback(
      ({ currentLocation, nextLocation }) =>
        dirty &&
        !released.current &&
        currentLocation.pathname !== nextLocation.pathname &&
        // The session ended: signing in again must stay possible.
        nextLocation.pathname !== '/login',
      [dirty],
    ),
  )
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => {
      if (!released.current) event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  return {
    release: useCallback(() => {
      released.current = true
    }, []),
    dialog: (
      <ConfirmDialog
        open={blocker.state === 'blocked'}
        onOpenChange={(open) => {
          if (!open && blocker.state === 'blocked') blocker.reset()
        }}
        title={t('unsaved.title')}
        description={t('unsaved.description')}
        action={t('unsaved.leave')}
        onConfirm={() => blocker.proceed?.()}
      />
    ),
  }
}
