import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Role, User } from '@/api/types'
import { useCan, useMe } from '@/app/session'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'
import { Button } from './ui/button'
import { Time } from './ui/data'
import { ConfirmDialog, Dialog } from './ui/dialog'
import { Field, FormError } from './ui/field'
import { Input, PasswordInput, Select } from './ui/input'
import { Notice } from './ui/notice'
import { Section } from './ui/page'
import { QueryView } from './ui/state'
import { Status } from './ui/status'
import { DataTable } from './ui/table'
import { toast } from './ui/toast'

const ROLES: Role[] = ['admin', 'operator', 'viewer']

export function AccountsSettings() {
  const { t } = useTranslation()
  const isAdmin = useCan('admin')
  return isAdmin ? <Accounts /> : <Notice tone="warn">{t('common.adminOnly')}</Notice>
}

function Accounts() {
  const { t } = useTranslation()
  const me = useMe()
  const users = useQuery(queries.users())
  const [adding, setAdding] = useState(false)
  const [dialog, setDialog] = useState<{ kind: 'reset' | 'delete' | 'disable'; user: User }>()
  const close = () => setDialog(undefined)
  const update = useAction({
    action: ({ user, ...body }: { user: User; role?: Role; disabled?: boolean }) =>
      api.patch('/api/users/{user_id}', { path: { user_id: user.id }, body }),
    success: (saved) => t('account.saved', { name: saved.username }),
    refresh: ['users'],
  })
  const remove = useAction({
    action: (user: User) => api.delete('/api/users/{user_id}', { path: { user_id: user.id } }),
    success: t('account.deleted'),
    refresh: ['users'],
  })
  return (
    <>
      <Section title={t('account.roles')}>
        <dl className="grid max-w-3xl grid-cols-[7.5rem_minmax(0,1fr)] gap-x-4 gap-y-1 border-t border-line pt-3">
          {ROLES.map((role) => (
            <div key={role} className="contents">
              <dt className="font-medium">{t(`account.role.${role}`)}</dt>
              <dd className="text-ink-2">{t(`account.roleHint.${role}`)}</dd>
            </div>
          ))}
        </dl>
      </Section>
      <Section
        title={t('settings.accounts')}
        actions={
          <Button variant="primary" onClick={() => setAdding(true)} icon={<Plus className="size-4" aria-hidden />}>
            {t('account.add')}
          </Button>
        }
      >
        <QueryView query={users}>
          {(data) => (
            <DataTable
              label={t('settings.accounts')}
              rows={data}
              rowKey={(row) => row.id}
              columns={[
                {
                  id: 'name',
                  header: t('session.username'),
                  phone: 'title',
                  cell: (row) => (
                    <span className="font-medium">
                      {row.username}
                      {row.id === me.id && <span className="font-normal text-ink-3"> ({t('account.you')})</span>}
                    </span>
                  ),
                },
                {
                  id: 'state',
                  header: t('execution.status'),
                  phone: 'corner',
                  cell: (row) => (
                    <Status tone={row.disabled ? 'idle' : 'ok'}>{t(row.disabled ? 'agent.state.disabled' : 'agent.state.enabled')}</Status>
                  ),
                },
                {
                  id: 'role',
                  header: t('account.roleLabel'),
                  cell: (row) => (
                    <Select
                      aria-label={t('account.roleOf', { name: row.username })}
                      value={row.role}
                      disabled={row.id === me.id || update.pending}
                      onChange={(event) => update.start({ user: row, role: event.target.value as Role })}
                      className="w-40"
                    >
                      {ROLES.map((role) => (
                        <option key={role} value={role}>
                          {t(`account.role.${role}`)}
                        </option>
                      ))}
                    </Select>
                  ),
                },
                {
                  id: 'login',
                  header: t('account.lastLogin'),
                  short: true,
                  show: 'wide',
                  cell: (row) => (row.last_login_at ? <Time value={row.last_login_at} /> : t('server.never')),
                },
                {
                  id: 'actions',
                  header: t('common.actions'),
                  align: 'right',
                  cell: (row) =>
                    row.id === me.id ? (
                      <span className="text-ink-3">{t('account.ownHint')}</span>
                    ) : (
                      <span className="inline-flex flex-wrap justify-end gap-2">
                        <Button aria-label={t('account.resetNamed', { name: row.username })} onClick={() => setDialog({ kind: 'reset', user: row })}>
                          {t('account.reset')}
                        </Button>
                        <Button
                          aria-label={t(row.disabled ? 'account.enableNamed' : 'account.disableNamed', { name: row.username })}
                          onClick={() => (row.disabled ? update.start({ user: row, disabled: false }) : setDialog({ kind: 'disable', user: row }))}
                        >
                          {t(row.disabled ? 'agent.enable' : 'agent.disable')}
                        </Button>
                        <Button variant="danger-outline" aria-label={t('common.deleteItem', { name: row.username })} onClick={() => setDialog({ kind: 'delete', user: row })}>
                          {t('common.delete')}
                        </Button>
                      </span>
                    ),
                },
              ]}
            />
          )}
        </QueryView>
      </Section>
      <Dialog
        open={adding}
        onOpenChange={setAdding}
        title={t('account.addTitle')}
        footer={
          <>
            <Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>
            <Button type="submit" form="user-form" variant="primary">
              {t('account.add')}
            </Button>
          </>
        }
      >
        <UserForm onSaved={() => setAdding(false)} />
      </Dialog>
      <Dialog
        open={dialog?.kind === 'reset'}
        onOpenChange={close}
        title={t('account.resetTitle', { name: dialog?.user.username ?? '' })}
        description={t('account.resetHint')}
        footer={
          <>
            <Button onClick={close}>{t('common.cancel')}</Button>
            <Button type="submit" form="reset-form" variant="primary">
              {t('account.reset')}
            </Button>
          </>
        }
      >
        {dialog?.kind === 'reset' && <ResetForm user={dialog.user} onSaved={close} />}
      </Dialog>
      <ConfirmDialog
        open={dialog?.kind === 'disable'}
        onOpenChange={close}
        title={t('account.disableTitle', { name: dialog?.user.username ?? '' })}
        description={t('account.disableHint')}
        action={t('agent.disable')}
        onConfirm={() => dialog && update.run({ user: dialog.user, disabled: true })}
      />
      <ConfirmDialog
        open={dialog?.kind === 'delete'}
        onOpenChange={close}
        title={t('account.deleteTitle', { name: dialog?.user.username ?? '' })}
        description={t('account.deleteHint')}
        action={t('account.delete')}
        onConfirm={() => dialog && remove.run(dialog.user)}
      />
    </>
  )
}

function UserForm({ onSaved }: { onSaved: () => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const form = useForm<{ username: string; password: string; role: Role }>({
    initial: { username: '', password: '', role: 'viewer' },
    validate: (values) => ({ username: check.username(values.username), password: check.password(values.password) }),
    codeFields: { name_taken: 'username', weak_password: 'password' },
    onSubmit: async (body) => {
      await api.post('/api/users', { body })
      await invalidate(client, 'users')
      toast.success(t('account.added', { name: body.username }))
      onSaved()
    },
  })
  return (
    <form id="user-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('session.username')} error={form.error('username')} required>
        {(props) => <Input {...props} {...form.input('username')} autoCapitalize="none" spellCheck={false} maxLength={40} autoFocus />}
      </Field>
      <Field label={t('session.password')} hint={t('setup.passwordHint')} error={form.error('password')} required>
        {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="new-password" />}
      </Field>
      <Field label={t('account.roleLabel')} hint={t(`account.roleHint.${form.values.role}`)}>
        {(props) => (
          <Select {...props} {...form.input('role')}>
            {ROLES.map((role) => (
              <option key={role} value={role}>
                {t(`account.role.${role}`)}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </form>
  )
}

function ResetForm({ user, onSaved }: { user: User; onSaved: () => void }) {
  const { t } = useTranslation()
  const form = useForm({
    initial: { password: '' },
    validate: (values) => ({ password: validators(t).password(values.password) }),
    codeFields: { weak_password: 'password' },
    onSubmit: async ({ password }) => {
      await api.patch('/api/users/{user_id}', { path: { user_id: user.id }, body: { password } })
      toast.success(t('account.resetDone', { name: user.username }))
      onSaved()
    },
  })
  return (
    <form id="reset-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('account.newPassword')} hint={t('setup.passwordHint')} error={form.error('password')} required>
        {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="new-password" autoFocus />}
      </Field>
    </form>
  )
}
