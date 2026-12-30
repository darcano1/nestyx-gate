import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Agent, Grant } from '@/api/types'
import { useCan } from '@/app/session'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { useNow } from '@/lib/use-now'
import { ModeBadge } from './states'
import { Button } from './ui/button'
import { Time } from './ui/data'
import { ConfirmDialog, Dialog } from './ui/dialog'
import { Field, FormError } from './ui/field'
import { Input, Select } from './ui/input'
import { Notice } from './ui/notice'
import { Section } from './ui/page'
import { QueryView } from './ui/state'
import { DataTable, type Column } from './ui/table'
import { toast } from './ui/toast'

export function AccessSection({ agent }: { agent: Agent }) {
  const { t } = useTranslation()
  const canEdit = useCan('admin')
  const now = useNow()
  const grants = useQuery(queries.grants())
  const access = useQuery(queries.agentAccess(agent.id))
  const settings = useQuery(queries.settings())
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Grant>()
  const remove = useAction({
    action: (grant: Grant) => api.delete('/api/grants/{grant_id}', { path: { grant_id: grant.id } }),
    success: t('agent.access.removed'),
    refresh: ['grants', 'agents', 'policies', 'executions', 'overview'],
  })
  const scope = (grant: Grant) =>
    grant.group ? t('server.throughGroup', { name: grant.group.name }) : (grant.server?.name ?? '')
  const columns: Column<Grant>[] = [
    {
      id: 'scope',
      header: t('agent.access.scope'),
      phone: 'title',
      cell: (row) => (
        <span className="font-medium">
          {row.server ? (
            <Link className="link" to={`/servers/${row.server.id}`}>
              {row.server.name}
            </Link>
          ) : (
            scope(row)
          )}
        </span>
      ),
    },
    {
      id: 'policy',
      header: t('server.policy'),
      cell: (row) => (
        <Link className="link" to={`/policies/${row.policy.id}`}>
          {row.policy.name}
        </Link>
      ),
    },
    { id: 'mode', header: t('server.mode'), phone: 'corner', cell: (row) => <ModeBadge mode={row.mode} /> },
    {
      id: 'expires',
      header: t('server.accessEnds'),
      cell: (row) =>
        row.expires_at ? (
          row.expires_at <= now ? (
            <span className="text-warn">{t('agent.access.expired')}</span>
          ) : (
            <Time value={row.expires_at} />
          )
        ) : (
          t('server.never')
        ),
    },
  ]
  if (canEdit) {
    columns.push({
      id: 'remove',
      header: t('common.actions'),
      align: 'right',
      cell: (row) => (
        <Button variant="danger-outline" aria-label={t('agent.access.removeNamed', { name: scope(row) })} onClick={() => setRemoving(row)}>
          {t('agent.access.remove')}
        </Button>
      ),
    })
  }
  const fullOff = settings.data?.full_access_enabled === false
  return (
    <>
      <Section
        title={t('agent.access.title')}
        actions={
          canEdit && (
            <Button onClick={() => setAdding(true)} icon={<Plus className="size-4" aria-hidden />}>
              {t('agent.access.add')}
            </Button>
          )
        }
      >
        <p className="mb-2 max-w-prose text-ink-2">{t('agent.access.hint')}</p>
        <QueryView query={grants}>
          {(data) => {
            const own = data.filter((grant) => grant.agent.id === agent.id)
            if (!own.length) return <p className="border-y border-line px-2 py-4 text-ink-2">{t('agent.access.none')}</p>
            return (
              <>
                {fullOff && own.some((grant) => grant.mode === 'full') && (
                  <Notice tone="warn" className="mb-2">
                    {t('agent.access.fullOff')}
                  </Notice>
                )}
                <DataTable label={t('agent.access.title')} rows={own} rowKey={(row) => row.id} columns={columns} />
              </>
            )
          }}
        </QueryView>
      </Section>
      <Section title={t('agent.access.effective')}>
        <p className="mb-2 max-w-prose text-ink-2">{t('agent.access.effectiveHint')}</p>
        <QueryView query={access}>
          {(data) =>
            data.length ? (
              <DataTable
                label={t('agent.access.effective')}
                rows={data}
                rowKey={(row) => row.server.id}
                columns={[
                  {
                    id: 'server',
                    header: t('execution.server'),
                    phone: 'title',
                    cell: (row) => (
                      <Link className="link font-medium" to={`/servers/${row.server.id}`}>
                        {row.server.name}
                      </Link>
                    ),
                  },
                  {
                    id: 'mode',
                    header: t('server.mode'),
                    phone: 'corner',
                    cell: (row) =>
                      row.mode ? <ModeBadge mode={row.mode} /> : <span className="text-ink-3">{t('agent.access.noAccess')}</span>,
                  },
                  { id: 'policy', header: t('server.policy'), cell: (row) => row.policy?.name ?? '—' },
                  {
                    id: 'source',
                    header: t('agent.access.source'),
                    cell: (row) =>
                      row.source === null
                        ? '—'
                        : row.source === 'server'
                          ? t('agent.access.direct')
                          : t('server.throughGroup', { name: row.source }),
                  },
                  {
                    id: 'expires',
                    header: t('server.accessEnds'),
                    cell: (row) => (row.expires_at ? <Time value={row.expires_at} /> : row.mode ? t('server.never') : '—'),
                  },
                ]}
              />
            ) : (
              <p className="border-y border-line px-2 py-4 text-ink-2">{t('agent.access.noServers')}</p>
            )
          }
        </QueryView>
      </Section>
      <Dialog
        open={adding}
        onOpenChange={setAdding}
        title={t('agent.access.addTitle', { name: agent.name })}
        description={t('agent.access.addHint')}
        footer={
          <>
            <Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>
            <Button type="submit" form="grant-form" variant="primary">
              {t('agent.access.add')}
            </Button>
          </>
        }
      >
        <GrantForm agent={agent} onSaved={() => setAdding(false)} />
      </Dialog>
      <ConfirmDialog
        open={removing !== undefined}
        onOpenChange={() => setRemoving(undefined)}
        title={t('agent.access.removeTitle', { name: removing ? scope(removing) : '' })}
        description={t('agent.access.removeHint')}
        action={t('agent.access.remove')}
        onConfirm={() => removing && remove.run(removing)}
      />
    </>
  )
}

function GrantForm({ agent, onSaved }: { agent: Agent; onSaved: () => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const servers = useQuery(queries.servers())
  const groups = useQuery(queries.groups())
  const policies = useQuery(queries.policies())
  const settings = useQuery(queries.settings())
  const form = useForm({
    initial: { scope: '', policy_id: '', expires: '' },
    validate: (values) => ({
      scope: values.scope ? undefined : t('validation.required'),
      policy_id: values.policy_id ? undefined : t('validation.required'),
      expires:
        values.expires && endOfDay(values.expires) <= Date.now() / 1000 ? t('agent.access.pastDate') : undefined,
    }),
    onSubmit: async ({ scope, policy_id, expires }) => {
      const [kind, id] = scope.split(':')
      await api.post('/api/grants', {
        body: {
          agent_id: agent.id,
          policy_id,
          server_id: kind === 'server' ? id : null,
          group_id: kind === 'group' ? id : null,
          expires_at: expires ? endOfDay(expires) : null,
        },
      })
      await invalidate(client, 'grants', 'agents', 'policies', 'executions', 'overview')
      toast.success(t('agent.access.added'))
      onSaved()
    },
  })
  const fullAvailable = settings.data?.full_access_enabled ?? false
  return (
    <form id="grant-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('agent.access.scope')} error={form.error('scope')} required>
        {(props) => (
          <Select {...props} {...form.input('scope')} autoFocus>
            <option value="">{t('agent.access.chooseScope')}</option>
            <optgroup label={t('nav.servers')}>
              {servers.data?.map((server) => (
                <option key={server.id} value={`server:${server.id}`}>
                  {server.alias}
                </option>
              ))}
            </optgroup>
            {groups.data && groups.data.length > 0 && (
              <optgroup label={t('server.groups')}>
                {groups.data.map((group) => (
                  <option key={group.id} value={`group:${group.id}`}>
                    {group.name}
                  </option>
                ))}
              </optgroup>
            )}
          </Select>
        )}
      </Field>
      <Field label={t('server.policy')} error={form.error('policy_id')} required>
        {(props) => (
          <Select {...props} {...form.input('policy_id')}>
            <option value="">{t('agent.access.choosePolicy')}</option>
            {policies.data?.map((policy) => (
              <option key={policy.id} value={policy.id} disabled={policy.mode === 'full' && !fullAvailable}>
                {policy.name} ({t(`mode.${policy.mode}`)})
              </option>
            ))}
          </Select>
        )}
      </Field>
      {policies.data && !policies.data.length && (
        <Notice>
          {t('agent.access.noPolicies')}{' '}
          <Link className="link" to="/policies/new">
            {t('policy.add')}
          </Link>
        </Notice>
      )}
      <Field label={t('agent.access.until')} hint={t('agent.access.untilHint')} error={form.error('expires')} optional>
        {(props) => <Input {...props} {...form.input('expires')} type="date" />}
      </Field>
    </form>
  )
}

/** The last second of that day where the administrator is, in seconds since the epoch. */
const endOfDay = (date: string) => Math.floor(new Date(`${date}T23:59:59`).getTime() / 1000)
