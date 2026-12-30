import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Settings } from '@/api/types'
import { useCan } from '@/app/session'
import { useForm } from '@/lib/use-form'
import { useUnsavedGuard } from '@/lib/use-unsaved-guard'
import { validators } from '@/lib/validate'
import { Button } from './ui/button'
import { ConfirmDialog } from './ui/dialog'
import { Field, FormError, FormSection } from './ui/field'
import { Checkbox, Input } from './ui/input'
import { Notice } from './ui/notice'
import { QueryView } from './ui/state'
import { toast } from './ui/toast'

/** Every number of SettingsModel with its limits, in the order it is shown. */
const NUMBERS = [
  ['requests_per_minute', 10, 6000],
  ['max_parallel_operations', 1, 50],
  ['max_transfer_mb', 1, 10240],
  ['approval_minutes', 1, 1440],
  ['session_idle_minutes', 1, 240],
  ['session_max_minutes', 5, 1440],
  ['job_retention_days', 1, 365],
  ['audit_retention_days', 30, 3650],
] as const
type NumberKey = (typeof NUMBERS)[number][0]

const SECTIONS: [title: 'limits' | 'time' | 'retention', keys: NumberKey[]][] = [
  ['limits', ['requests_per_minute', 'max_parallel_operations', 'max_transfer_mb']],
  ['time', ['approval_minutes', 'session_idle_minutes', 'session_max_minutes']],
  ['retention', ['job_retention_days', 'audit_retention_days']],
]

export function GeneralSettings() {
  const settings = useQuery(queries.settings())
  return <QueryView query={settings}>{(data) => <Form settings={data} />}</QueryView>
}

const fields = (settings: Settings) => ({
  full: settings.full_access_enabled,
  ...(Object.fromEntries(NUMBERS.map(([key]) => [key, String(settings[key])])) as Record<NumberKey, string>),
})

function Form({ settings }: { settings: Settings }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const canEdit = useCan('admin')
  const check = validators(t)
  const [confirming, setConfirming] = useState(false)
  // What the gateway has now; the form counts as changed only when it differs from this.
  const saved = fields(settings)
  const form = useForm({
    initial: saved,
    validate: (values) => Object.fromEntries(NUMBERS.map(([key, min, max]) => [key, check.number(values[key], min, max)])),
    onSubmit: async (values) => {
      const body: Settings = {
        full_access_enabled: values.full,
        ...(Object.fromEntries(NUMBERS.map(([key]) => [key, Number(values[key])])) as Record<NumberKey, number>),
      }
      await api.put('/api/settings', { body })
      await invalidate(client, 'settings', 'overview', 'agents', 'grants', 'executions')
      toast.success(t('settings.saved'))
    },
  })
  const { values } = form
  const dirty = (Object.keys(saved) as (keyof typeof saved)[]).some((key) => saved[key] !== values[key])
  const guard = useUnsavedGuard(dirty)
  return (
    <form {...form.formProps}>
      {!canEdit && <Notice className="mb-4">{t('settings.readOnly')}</Notice>}
      <FormSection title={t('overview.fullAccess')} description={t('settings.fullDescription')}>
        <Checkbox
          label={t('settings.full')}
          hint={t('settings.fullHint')}
          disabled={!canEdit}
          checked={values.full}
          onCheckedChange={(checked) => (checked && !settings.full_access_enabled ? setConfirming(true) : form.set('full', checked))}
        />
        {values.full && (
          <Notice tone="warn">{t('policy.fullWarning')}</Notice>
        )}
        {!values.full && settings.full_access_enabled && <Notice tone="warn">{t('settings.fullOffEffect')}</Notice>}
      </FormSection>
      {SECTIONS.map(([section, keys]) => (
        <FormSection key={section} title={t(`settings.section.${section}`)}>
          {keys.map((key) => (
            <Field key={key} label={t(`settings.field.${key}`)} hint={t(`settings.fieldHint.${key}`)} error={form.error(key)} className="max-w-md">
              {(props) => <Input {...props} {...form.input(key)} inputMode="numeric" disabled={!canEdit} />}
            </Field>
          ))}
        </FormSection>
      ))}
      {canEdit && (
        <div className="sticky bottom-0 z-20 -mx-4 space-y-2 border-t border-line bg-canvas px-4 py-3 md:-mx-8 md:px-8">
          <FormError message={form.formError} />
          <div className="flex justify-end">
            <Button type="submit" variant="primary" busy={form.pending} disabled={!dirty}>
              {t('common.save')}
            </Button>
          </div>
        </div>
      )}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('settings.fullTitle')}
        description={t('settings.fullConfirm')}
        action={t('settings.fullAction')}
        typed={t('settings.fullTyped')}
        onConfirm={() => form.set('full', true)}
      />
      {guard.dialog}
    </form>
  )
}
