import { useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate } from '@/api/queries'
import type { Agent, AgentToken } from '@/api/types'
import { useCan } from '@/app/session'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { useNow } from '@/lib/use-now'
import { validators } from '@/lib/validate'
import { tokenState } from './agent-status'
import { ClientSetup, TokenReveal } from './client-setup'
import { Button } from './ui/button'
import { Time } from './ui/data'
import { ConfirmDialog, Dialog } from './ui/dialog'
import { Field, FormError } from './ui/field'
import { Input } from './ui/input'
import { Section } from './ui/page'
import { Status } from './ui/status'
import { DataTable, type Column } from './ui/table'

export function TokenSection({ agent }: { agent: Agent }) {
  const { t } = useTranslation()
  const canEdit = useCan('admin')
  const now = useNow()
  const [creating, setCreating] = useState(false)
  // Only in memory, and gone as soon as the dialog closes.
  const [issued, setIssued] = useState<string>()
  const [revoking, setRevoking] = useState<AgentToken>()
  const revoke = useAction({
    action: (token: AgentToken) =>
      api.delete('/api/agents/{agent_id}/tokens/{token_id}', { path: { agent_id: agent.id, token_id: token.id } }),
    success: t('agent.token.revokedToast'),
    refresh: ['agents', 'executions', 'overview'],
  })
  const columns: Column<AgentToken>[] = [
    {
      id: 'label',
      header: t('agent.token.label'),
      phone: 'title',
      cell: (row) => <span className="font-medium [overflow-wrap:anywhere]">{row.label}</span>,
    },
    {
      id: 'state',
      header: t('execution.status'),
      phone: 'corner',
      cell: (row) => {
        const state = tokenState(row, now)
        return (
          <Status tone={state === 'active' ? 'ok' : state === 'revoked' ? 'danger' : 'idle'}>
            {t(`agent.token.state.${state}`)}
          </Status>
        )
      },
    },
    { id: 'expires', header: t('agent.token.expires'), short: true, cell: (row) => <Time value={row.expires_at} /> },
    {
      id: 'used',
      header: t('agent.lastUsed'),
      cell: (row) =>
        row.last_used_at ? (
          <>
            <Time value={row.last_used_at} />
            {row.last_ip && <span className="block font-mono text-sm text-ink-3">{row.last_ip}</span>}
          </>
        ) : (
          t('server.never')
        ),
    },
  ]
  if (canEdit && agent.tokens.some((token) => tokenState(token, now) === 'active')) {
    columns.push({
      id: 'revoke',
      header: t('common.actions'),
      align: 'right',
      cell: (row) =>
        tokenState(row, now) === 'active' ? (
          <Button variant="danger-outline" aria-label={t('agent.token.revokeNamed', { name: row.label })} onClick={() => setRevoking(row)}>
            {t('agent.token.revoke')}
          </Button>
        ) : null,
    })
  }
  return (
    <Section
      title={t('agent.token.title')}
      actions={
        canEdit && (
          <Button onClick={() => setCreating(true)} icon={<Plus className="size-4" aria-hidden />}>
            {t('agent.token.create')}
          </Button>
        )
      }
    >
      <p className="mb-2 max-w-prose text-ink-2">{t('agent.token.hint')}</p>
      {agent.tokens.length ? (
        <DataTable label={t('agent.token.title')} rows={agent.tokens} rowKey={(row) => row.id} columns={columns} />
      ) : (
        <p className="border-y border-line px-2 py-4 text-ink-2">{t('agent.token.none')}</p>
      )}
      <Dialog
        open={creating}
        onOpenChange={setCreating}
        title={t('agent.token.createTitle', { name: agent.name })}
        footer={
          <>
            <Button onClick={() => setCreating(false)}>{t('common.cancel')}</Button>
            <Button type="submit" form="token-form" variant="primary">
              {t('agent.token.create')}
            </Button>
          </>
        }
      >
        <TokenForm
          agent={agent}
          onCreated={(token) => {
            setCreating(false)
            setIssued(token)
          }}
        />
      </Dialog>
      <Dialog
        open={issued !== undefined}
        onOpenChange={() => setIssued(undefined)}
        size="lg"
        title={t('agent.token.createdTitle')}
        footer={
          <Button variant="primary" onClick={() => setIssued(undefined)}>
            {t('agent.token.done')}
          </Button>
        }
      >
        {issued && (
          <div className="space-y-6">
            <div>
              <TokenReveal token={issued} agentName={agent.name} />
            </div>
            <ClientSetup />
          </div>
        )}
      </Dialog>
      <ConfirmDialog
        open={revoking !== undefined}
        onOpenChange={() => setRevoking(undefined)}
        title={t('agent.token.revokeTitle', { name: revoking?.label ?? '' })}
        description={t('agent.token.revokeHint')}
        action={t('agent.token.revoke')}
        onConfirm={() => revoking && revoke.run(revoking)}
      />
    </Section>
  )
}

function TokenForm({ agent, onCreated }: { agent: Agent; onCreated: (token: string) => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const form = useForm({
    initial: { label: '', days: '90' },
    validate: (values) => ({ label: check.required(values.label), days: check.number(values.days, 1, 365) }),
    onSubmit: async ({ label, days }) => {
      // Not a mutation of the query client: the token must not end up in a cache.
      const created = await api.post('/api/agents/{agent_id}/tokens', {
        path: { agent_id: agent.id },
        body: { label, expires_in_days: Number(days) },
      })
      void invalidate(client, 'agents', 'overview')
      onCreated(created.token)
    },
  })
  return (
    <form id="token-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('onboarding.access.tokenLabel')} hint={t('agent.token.labelHint')} error={form.error('label')} required>
        {(props) => <Input {...props} {...form.input('label')} maxLength={80} autoFocus />}
      </Field>
      <Field label={t('onboarding.access.days')} error={form.error('days')} required>
        {(props) => <Input {...props} {...form.input('days')} inputMode="numeric" />}
      </Field>
    </form>
  )
}
