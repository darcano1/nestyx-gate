import { useQuery } from '@tanstack/react-query'
import { Check, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Approval } from '@/api/types'
import { useCan } from '@/app/session'
import { ApprovalStatus, EnvironmentBadge } from '@/components/states'
import { Button } from '@/components/ui/button'
import { CodeBlock, Duration, Time } from '@/components/ui/data'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Notice } from '@/components/ui/notice'
import { PageHeader, Section } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { Badge } from '@/components/ui/status'
import { DataTable } from '@/components/ui/table'
import { cn } from '@/lib/cn'
import { useAction } from '@/lib/use-action'
import { useNow } from '@/lib/use-now'

export default function ApprovalsPage() {
  const { t } = useTranslation()
  const approvals = useQuery(queries.approvals())
  const canDecide = useCan('operator')
  return (
    <>
      <PageHeader title={t('nav.approvals')} description={t('approval.description')} />
      <QueryView query={approvals}>
        {(items) => {
          const waiting = items.filter((item) => item.state === 'pending')
          const decided = items.filter((item) => item.state !== 'pending')
          return (
            <>
              <p role="status" className="sr-only">
                {t('approval.waiting', { count: waiting.length })}
              </p>
              {!canDecide && waiting.length > 0 && <Notice className="mb-4">{t('approval.viewerHint')}</Notice>}
              {waiting.length ? (
                <ul className="mb-10 space-y-8">
                  {waiting.map((item) => (
                    <Request key={item.id} approval={item} />
                  ))}
                </ul>
              ) : (
                <div className="mb-10">
                  <EmptyState title={t('approval.empty')}>{t('approval.emptyHint')}</EmptyState>
                </div>
              )}
              {decided.length > 0 && <Decided approvals={decided} />}
            </>
          )
        }}
      </QueryView>
    </>
  )
}

function Request({ approval }: { approval: Approval }) {
  const { t } = useTranslation()
  const canDecide = useCan('operator')
  const servers = useQuery(queries.servers())
  const environment = servers.data?.find((server) => server.id === approval.server.id)?.environment
  const left = approval.expires_at - useNow(1)
  const [reason, setReason] = useState('')
  const decide = useAction({
    action: (approve: boolean) =>
      api.post('/api/approvals/{approval_id}/decision', {
        path: { approval_id: approval.id },
        body: { approve, reason: reason.trim() },
      }),
    success: (_, approve) => t(approve ? 'approval.approvedToast' : 'approval.deniedToast', { agent: approval.agent.name }),
    refresh: ['approvals', 'overview', 'audit'],
  })
  return (
    <li className="border-t border-line pt-4">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h2 className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-md">
          {t(`approval.ask.${approval.operation}`, { agent: approval.agent.name, server: approval.server.name })}
          {environment && <EnvironmentBadge value={environment} />}
        </h2>
        <p className={cn('text-ink-2', left < 300 && 'font-medium text-warn')}>
          {left > 0 ? (
            <>
              {t('approval.expiresIn')} <Duration seconds={left} />
            </>
          ) : (
            t('approval.state.expired')
          )}
        </p>
      </div>
      <CodeBlock code={approval.summary} label={t('approval.exactRequest')} wrap copy={false} />
      <p className="mt-1.5 text-sm text-ink-3">
        {t('approval.asked')} <Time value={approval.created_at} />
      </p>
      {canDecide && left > 0 && (
        <div className="mt-4 flex flex-wrap items-end gap-2">
          <Field label={t('approval.reason')} optional className="max-w-xl flex-1 basis-64">
            {(props) => (
              <Input {...props} value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)} placeholder={t('approval.reasonHint')} />
            )}
          </Field>
          <Button
            variant="danger-outline"
            busy={decide.input === false}
            disabled={decide.input === true}
            icon={<X className="size-4" aria-hidden />}
            onClick={() => decide.start(false)}
          >
            {t('approval.deny')}
          </Button>
          <Button
            variant="primary"
            busy={decide.input === true}
            disabled={decide.input === false}
            icon={<Check className="size-4" aria-hidden />}
            onClick={() => decide.start(true)}
          >
            {t('approval.approve')}
          </Button>
        </div>
      )}
    </li>
  )
}

function Decided({ approvals }: { approvals: Approval[] }) {
  const { t } = useTranslation()
  return (
    <Section title={t('approval.decided')}>
      <DataTable
        label={t('approval.decided')}
        rows={approvals}
        rowKey={(row) => row.id}
        columns={[
          {
            id: 'request',
            header: t('approval.request'),
            phone: 'title',
            className: 'max-w-0 w-2/5',
            cell: (row) => (
              <span className="block truncate font-mono text-sm" title={row.summary}>
                {row.summary}
              </span>
            ),
          },
          { id: 'operation', header: t('approval.operation'), show: 'wide', cell: (row) => <Badge>{t(`approval.operations.${row.operation}`)}</Badge> },
          { id: 'agent', header: t('execution.agent'), short: true, cell: (row) => row.agent.name },
          { id: 'server', header: t('execution.server'), short: true, cell: (row) => row.server.name },
          { id: 'state', header: t('approval.decision'), cell: (row) => <ApprovalStatus state={row.state} /> },
          {
            id: 'by',
            header: t('approval.decidedBy'),
            cell: (row) => (
              <>
                {row.decided_by ?? '–'}
                {row.reason && <span className="block text-sm text-ink-3">{row.reason}</span>}
              </>
            ),
          },
          { id: 'time', header: t('approval.when'), align: 'right', short: true, cell: (row) => <Time value={row.decided_at ?? row.expires_at} /> },
        ]}
      />
    </Section>
  )
}
