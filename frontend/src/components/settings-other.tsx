import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import { useMe } from '@/app/session'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'
import { ClientSetup } from './client-setup'
import { Button } from './ui/button'
import { CodeBlock, KeyValueList, Mono } from './ui/data'
import { Field, FormError } from './ui/field'
import { PasswordInput } from './ui/input'
import { Section } from './ui/page'
import { toast } from './ui/toast'

export function OwnAccountSettings() {
  const { t } = useTranslation()
  const me = useMe()
  // A new key after saving empties the fields again.
  const [round, setRound] = useState(0)
  return (
    <div className="max-w-md">
      <KeyValueList
        className="mb-6"
        items={[
          [t('session.username'), me.username],
          [t('account.roleLabel'), t(`account.role.${me.role}`)],
        ]}
      />
      <h2 className="mb-1 text-md">{t('account.changeTitle')}</h2>
      <p className="mb-4 text-ink-2">{t('account.changeHint')}</p>
      <PasswordForm key={round} onSaved={() => setRound(round + 1)} />
    </div>
  )
}

function PasswordForm({ onSaved }: { onSaved: () => void }) {
  const { t } = useTranslation()
  const check = validators(t)
  const form = useForm({
    initial: { current_password: '', new_password: '', repeat: '' },
    validate: (values) => ({
      current_password: values.current_password ? undefined : t('validation.required'),
      new_password: check.password(values.new_password),
      repeat: values.repeat === values.new_password ? undefined : t('setup.mismatch'),
    }),
    codeFields: { wrong_password: 'current_password', weak_password: 'new_password' },
    onSubmit: async ({ current_password, new_password }) => {
      await api.post('/api/auth/password', { body: { current_password, new_password } })
      toast.success(t('account.changed'))
      onSaved()
    },
  })
  return (
    <form {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('account.currentPassword')} error={form.error('current_password')} required>
        {(props) => <PasswordInput {...props} {...form.input('current_password')} autoComplete="current-password" />}
      </Field>
      <Field label={t('account.newPassword')} hint={t('setup.passwordHint')} error={form.error('new_password')} required>
        {(props) => <PasswordInput {...props} {...form.input('new_password')} autoComplete="new-password" />}
      </Field>
      <Field label={t('setup.repeat')} error={form.error('repeat')} required>
        {(props) => <PasswordInput {...props} {...form.input('repeat')} autoComplete="new-password" />}
      </Field>
      <Button type="submit" variant="primary" busy={form.pending}>
        {t('account.change')}
      </Button>
    </form>
  )
}

const BACKUP = `sudo nestyx-gate backup create /root/nestyx-$(date +%F).ngbak`
const RESTORE = `sudo systemctl stop nestyx-gate-mcp nestyx-gate-control nestyx-gate-executor
sudo nestyx-gate restore /root/nestyx-<date>.ngbak
sudo systemctl start nestyx-gate-executor nestyx-gate-control nestyx-gate-mcp
sudo nestyx-gate doctor`
const ROTATE = `sudo systemctl stop nestyx-gate-executor
sudo nestyx-gate vault rotate-key
sudo systemctl start nestyx-gate-executor`

export function ConnectionSettings() {
  const { t } = useTranslation()
  const me = useMe()
  const configs = useQuery(queries.clientConfigs())
  // The address is only part of the snippets; the Claude Code one names it directly.
  const address = configs.data?.map((config) => /https:\/\/[^\s"']+\/mcp/.exec(config.content)?.[0]).find(Boolean)
  return (
    <div className="max-w-3xl">
      <KeyValueList
        className="mb-8 border-y border-line py-3"
        items={[
          [t('settings.mcp'), address && <Mono copy>{address}</Mono>],
          [t('overview.version'), <Mono key="version">{me.version}</Mono>],
        ]}
      />
      <div className="mb-8 space-y-8">
        <ClientSetup />
      </div>
      <Section title={t('settings.maintenance')}>
        <p className="mb-3 max-w-prose text-ink-2">{t('settings.maintenanceHint')}</p>
        <div className="space-y-3">
          <CodeBlock code={BACKUP} label={t('settings.backup')} />
          <CodeBlock code={RESTORE} label={t('settings.restore')} />
          <CodeBlock code={ROTATE} label={t('settings.rotate')} />
        </div>
      </Section>
    </div>
  )
}
