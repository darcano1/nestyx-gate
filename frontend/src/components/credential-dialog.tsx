import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate } from '@/api/queries'
import type { Credential } from '@/api/types'
import { toast } from '@/components/ui/toast'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'
import { Button } from './ui/button'
import { Dialog } from './ui/dialog'
import { Field, FormError } from './ui/field'
import { FileText } from './ui/file-text'
import { Input, PasswordInput } from './ui/input'

/** Creates an SSH key on the gateway or takes over an existing private key. */
export function CredentialDialog({
  mode,
  onClose,
  onCreated,
}: {
  /** null keeps the dialog closed. */
  mode: 'generate' | 'import' | null
  onClose: () => void
  onCreated: (credential: Credential) => void
}) {
  const { t } = useTranslation()
  // The content stays in place while the dialog closes.
  const [last, setLast] = useState<'generate' | 'import'>('generate')
  if (mode && mode !== last) setLast(mode)
  return (
    <Dialog
      open={mode !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={t(`credential.${last}.title`)}
      description={t(`credential.${last}.description`)}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="credential-form" variant="primary">
            {t(`credential.${last}.action`)}
          </Button>
        </>
      }
    >
      <CredentialForm key={last} mode={last} onCreated={onCreated} />
    </Dialog>
  )
}

function CredentialForm({ mode, onCreated }: { mode: 'generate' | 'import'; onCreated: (credential: Credential) => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const form = useForm({
    initial: { name: '', private_key: '', passphrase: '' },
    validate: (values) => ({
      name: check.required(values.name),
      private_key: mode === 'import' ? check.required(values.private_key) : undefined,
    }),
    codeFields: { name_taken: 'name' },
    onSubmit: async ({ name, private_key, passphrase }) => {
      const credential =
        mode === 'generate'
          ? await api.post('/api/credentials/generate', { body: { name } })
          : await api.post('/api/credentials/import', { body: { name, private_key, passphrase: passphrase || null } })
      await invalidate(client, 'credentials')
      toast.success(t(`credential.${mode}.done`, { name: credential.name }))
      onCreated(credential)
    },
  })
  return (
    <form id="credential-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('credential.name')} hint={t('credential.nameHint')} error={form.error('name')} required>
        {(props) => <Input {...props} {...form.input('name')} maxLength={80} autoFocus />}
      </Field>
      {mode === 'import' && (
        <>
          <Field label={t('credential.privateKey')} error={form.error('private_key')} required>
            {(props) => (
              <FileText
                {...props}
                value={form.values.private_key}
                onChange={(value) => form.set('private_key', value)}
                onFiles={([file]) => {
                  if (file) form.set('private_key', file.text)
                }}
                placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
              />
            )}
          </Field>
          <Field
            label={t('credential.passphrase')}
            hint={t('credential.passphraseHint')}
            error={form.error('passphrase')}
            optional
          >
            {(props) => <PasswordInput {...props} {...form.input('passphrase')} autoComplete="off" />}
          </Field>
        </>
      )}
    </form>
  )
}
