import { useQuery } from '@tanstack/react-query'
import { OctagonX } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { KillSwitchResult } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Time } from '@/components/ui/data'
import { ConfirmDialog, Dialog } from '@/components/ui/dialog'
import { Field, FormError } from '@/components/ui/field'
import { Textarea } from '@/components/ui/input'
import { Status } from '@/components/ui/status'
import { toast } from '@/components/ui/toast'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { useQueryClient } from '@tanstack/react-query'
import { useCan } from './session'

/** While agents may work: the state in words and the way to stop them. */
export function AgentAccessControl() {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const canStop = useCan('operator')
  return (
    <div className="flex items-center gap-4">
      <Status tone="ok" className="text-ink-2 max-sm:hidden">
        {t('killSwitch.allowed')}
      </Status>
      {canStop && (
        <Button variant="danger-outline" onClick={() => setOpen(true)} icon={<OctagonX className="size-4" aria-hidden />}>
          {t('killSwitch.stop')}
        </Button>
      )}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title={t('killSwitch.stopTitle')}
        description={t('killSwitch.stopDescription')}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>{t('common.cancel')}</Button>
            <Button type="submit" form="stop-agents" variant="danger">
              {t('killSwitch.stop')}
            </Button>
          </>
        }
      >
        <StopForm onDone={() => setOpen(false)} />
      </Dialog>
    </div>
  )
}

function StopForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const form = useForm({
    initial: { reason: '' },
    onSubmit: async ({ reason }) => {
      const result: KillSwitchResult = await api.post('/api/kill-switch', { body: { active: true, reason } })
      await invalidate(client, 'overview', 'audit', 'executions')
      // An error toast stays until it is dismissed: this must not be missed.
      if (!result.worker_reached) toast.error(t('killSwitch.workerMissing'))
      else toast.success(t('killSwitch.stoppedToast'))
      if (result.unconfirmed > 0) toast.error(t('killSwitch.unconfirmed', { count: result.unconfirmed }))
      onDone()
    },
  })
  return (
    <form id="stop-agents" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('killSwitch.reason')} hint={t('killSwitch.reasonHint')} error={form.error('reason')} optional>
        {(props) => <Textarea {...props} {...form.input('reason')} rows={2} maxLength={500} autoFocus />}
      </Field>
    </form>
  )
}

/** While everything is stopped this replaces the top bar's content; the bar itself turns red. */
export function StoppedNotice() {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const canRelease = useCan('admin')
  // The overview only says that the switch is active; who and why is in the audit log.
  const { data } = useQuery(queries.audit({ q: 'kill_switch.activate', limit: 1 }))
  const entry = data?.items[0]
  const reason = typeof entry?.detail.reason === 'string' ? entry.detail.reason : null
  const release = useAction({
    action: () => api.post('/api/kill-switch', { body: { active: false, reason: '' } }),
    success: t('killSwitch.releasedToast'),
    refresh: ['overview', 'audit'],
  })
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-start gap-x-4 gap-y-2 max-sm:pt-3 max-sm:pb-1 sm:items-center">
      <OctagonX className="size-5 shrink-0" aria-hidden />
      <div role="alert" className="min-w-0 flex-1 basis-60">
        <strong className="font-semibold">{t('killSwitch.stopped')}</strong>{' '}
        {entry && (
          <span>
            {t('killSwitch.stoppedBy', { name: entry.actor_name })} <Time value={entry.ts} />
            {reason && <span className="[overflow-wrap:anywhere]">. {t('killSwitch.why', { reason })}</span>}
          </span>
        )}
      </div>
      {canRelease ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="control-height shrink-0 rounded-md bg-white px-3 font-medium text-[oklch(0.3_0.1_27)] hover:bg-white/90 focus-visible:outline-white"
        >
          {t('killSwitch.release')}
        </button>
      ) : (
        <span>{t('killSwitch.adminOnly')}</span>
      )}
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={t('killSwitch.releaseTitle')}
        description={t('killSwitch.releaseDescription')}
        action={t('killSwitch.release')}
        onConfirm={() => release.run(undefined)}
      />
    </div>
  )
}
