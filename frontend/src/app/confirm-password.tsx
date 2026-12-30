import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, connectClient } from '@/api/client'
import { queries } from '@/api/queries'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Field, FormError } from '@/components/ui/field'
import { PasswordInput } from '@/components/ui/input'
import { useForm } from '@/lib/use-form'

/**
 * Answers `confirmation_required` for the whole application: the API client asks here, waits, and
 * repeats the request that was refused. Pages do nothing special. Mounted once, at the root.
 */
export function PasswordConfirmation() {
  const client = useQueryClient()
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const waiting = useRef<((confirmed: boolean) => void)[]>([])

  const settle = (confirmed: boolean) => {
    waiting.current.splice(0).forEach((resolve) => resolve(confirmed))
    setOpen(false)
  }

  useEffect(() => {
    connectClient({
      signedOut: () => client.setQueryData(queries.me().queryKey, null),
      askForPassword: () =>
        new Promise((resolve) => {
          waiting.current.push(resolve)
          setOpen(true)
        }),
    })
  }, [client])

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) settle(false)
      }}
      title={t('confirmPassword.title')}
      description={t('confirmPassword.description')}
      footer={
        <>
          <Button onClick={() => settle(false)}>{t('common.cancel')}</Button>
          <Button type="submit" form="confirm-password" variant="primary">
            {t('confirmPassword.action')}
          </Button>
        </>
      }
    >
      <PasswordForm onConfirmed={() => settle(true)} />
    </Dialog>
  )
}

function PasswordForm({ onConfirmed }: { onConfirmed: () => void }) {
  const { t } = useTranslation()
  const form = useForm({
    initial: { password: '' },
    validate: ({ password }) => ({ password: password ? undefined : t('validation.required') }),
    codeFields: { wrong_password: 'password' },
    onSubmit: async (body) => {
      await api.post('/api/auth/confirm', { body })
      onConfirmed()
    },
  })
  return (
    <form id="confirm-password" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('session.password')} error={form.error('password')}>
        {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="current-password" autoFocus />}
      </Field>
    </form>
  )
}
