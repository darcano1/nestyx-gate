import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Navigate, useSearchParams } from 'react-router'
import { api, setCsrfToken } from '@/api/client'
import { queries } from '@/api/queries'
import { GatePage } from '@/app/gate-page'
import { Button } from '@/components/ui/button'
import { Field, FormError } from '@/components/ui/field'
import { Input, PasswordInput } from '@/components/ui/input'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'

/** Only paths of this application, never another site. */
const safePath = (path: string | null) => (path && /^\/(?![/\\])/.test(path) ? path : '/')

export default function LoginPage() {
  const { t } = useTranslation()
  const client = useQueryClient()
  const [search] = useSearchParams()
  const me = useQuery(queries.me())
  const setup = useQuery(queries.setup())
  const next = safePath(search.get('next'))
  const check = validators(t)
  const form = useForm({
    initial: { username: '', password: '' },
    validate: (values) => ({
      username: check.required(values.username),
      password: values.password ? undefined : t('validation.required'),
    }),
    onSubmit: async (values) => {
      const user = await api.post('/api/auth/login', { body: { ...values, username: values.username.trim() } })
      setCsrfToken(user.csrf_token)
      client.setQueryData(queries.me().queryKey, user)
    },
  })

  if (me.data) return <Navigate to={next} replace />
  if (setup.data?.needs_setup) return <Navigate to="/setup" replace />
  return (
    <GatePage title={t('login.title')} description={next === '/' ? undefined : t('login.continue')}>
      <form {...form.formProps} className="space-y-4">
        <FormError message={form.formError ?? (setup.error ? setup.error.message : undefined)} />
        <Field label={t('session.username')} error={form.error('username')}>
          {(props) => (
            <Input
              {...props}
              {...form.input('username')}
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              maxLength={40}
              autoFocus
            />
          )}
        </Field>
        <Field label={t('session.password')} error={form.error('password')}>
          {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="current-password" />}
        </Field>
        <Button type="submit" variant="primary" size="lg" busy={form.pending} className="w-full">
          {t('login.action')}
        </Button>
        <p className="text-sm text-ink-2">{t('login.forgot')}</p>
      </form>
    </GatePage>
  )
}
