import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Navigate } from 'react-router'
import { api, setCsrfToken } from '@/api/client'
import { queries } from '@/api/queries'
import { GatePage } from '@/app/gate-page'
import { SplashScreen } from '@/app/splash'
import { Button } from '@/components/ui/button'
import { Mono } from '@/components/ui/data'
import { Field, FormError } from '@/components/ui/field'
import { Input, PasswordInput } from '@/components/ui/input'
import { ErrorState } from '@/components/ui/state'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'

export default function SetupPage() {
  const { t } = useTranslation()
  const client = useQueryClient()
  const setup = useQuery(queries.setup())
  const me = useQuery(queries.me())
  const check = validators(t)
  const form = useForm({
    initial: { token: '', username: 'admin', password: '', repeat: '' },
    validate: (values) => ({
      token: check.required(values.token),
      username: check.username(values.username.trim()),
      password: check.password(values.password),
      repeat: values.repeat === values.password ? undefined : t('setup.mismatch'),
    }),
    codeFields: { invalid_setup_token: 'token', weak_password: 'password' },
    onSubmit: async ({ token, username, password }) => {
      const user = await api.post('/api/setup', { body: { token: token.trim(), username: username.trim(), password } })
      setCsrfToken(user.csrf_token)
      client.setQueryData(queries.me().queryKey, user)
      client.setQueryData(queries.setup().queryKey, { needs_setup: false })
    },
  })

  if (setup.error) {
    return (
      <GatePage title={t('setup.title')}>
        <ErrorState error={setup.error} onRetry={() => void setup.refetch()} />
      </GatePage>
    )
  }
  if (!setup.data || me.isPending) return <SplashScreen />
  if (!setup.data.needs_setup) return <Navigate to={me.data ? '/onboarding' : '/login'} replace />
  return (
    <GatePage title={t('setup.title')} description={t('setup.description')}>
      <form {...form.formProps} className="space-y-4">
        <FormError message={form.formError} />
        <Field
          label={t('setup.token')}
          error={form.error('token')}
          hint={
            <>
              {t('setup.tokenHint')} <Mono copy>nestyx-gate setup-token</Mono>
            </>
          }
          required
        >
          {(props) => (
            <Input {...props} {...form.input('token')} mono autoCapitalize="none" spellCheck={false} maxLength={200} autoFocus />
          )}
        </Field>
        <Field label={t('session.username')} error={form.error('username')} required>
          {(props) => (
            <Input {...props} {...form.input('username')} autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={40} />
          )}
        </Field>
        <Field label={t('session.password')} hint={t('setup.passwordHint')} error={form.error('password')} required>
          {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="new-password" maxLength={256} />}
        </Field>
        <Field label={t('setup.repeat')} error={form.error('repeat')} required>
          {(props) => <PasswordInput {...props} {...form.input('repeat')} autoComplete="new-password" maxLength={256} />}
        </Field>
        <Button type="submit" variant="primary" size="lg" busy={form.pending} className="w-full">
          {t('setup.action')}
        </Button>
      </form>
    </GatePage>
  )
}
