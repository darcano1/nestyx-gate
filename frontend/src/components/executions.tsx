import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import type { Execution } from '@/api/types'
import { useCan } from '@/app/session'
import { useAction } from '@/lib/use-action'
import { ExecutionOutputView } from './execution-output'
import { ExecutionStatus, isStopping } from './states'
import { Button } from './ui/button'
import { CodeBlock, Duration, Elapsed, KeyValueList, Time } from './ui/data'
import { SidePanel } from './ui/dialog'
import { Notice } from './ui/notice'
import { DataTable, RowControl, type Column } from './ui/table'

/** Stops one operation. For operators; hidden from everyone else and once it has finished. */
export function StopExecution({ execution }: { execution: Execution }) {
  const { t } = useTranslation()
  const canStop = useCan('operator')
  const stop = useAction({
    action: () => api.post('/api/executions/{execution_id}/cancel', { path: { execution_id: execution.id } }),
    success: t('execution.stopped'),
    refresh: ['executions', 'overview', 'agents'],
  })
  if (!canStop || execution.state !== 'running' || isStopping(execution)) return null
  return (
    <Button variant="danger-outline" busy={stop.pending} onClick={() => stop.start(undefined)}>
      {t('execution.stop')}
    </Button>
  )
}

/** Commands, jobs, workflows and sessions as rows; a row opens its facts beside the list. */
export function ExecutionTable({
  label,
  executions,
  hideServer,
  onSelect,
}: {
  label: string
  executions: Execution[]
  hideServer?: boolean
  /** The page opens the details itself, for example to keep the choice in the address. */
  onSelect?: (id: string) => void
}) {
  const { t } = useTranslation()
  const [openId, setOpenId] = useState<string>()
  const [last, setLast] = useState<Execution>()
  const open = executions.find((execution) => execution.id === openId)
  if (open && open !== last) setLast(open)
  const columns: (Column<Execution> | false)[] = [
    {
      id: 'title',
      header: t('execution.request'),
      phone: 'title',
      className: 'max-w-0 w-full',
      cell: (row) => (
        <button
          type="button"
          onClick={() => (onSelect ?? setOpenId)(row.id)}
          className="block max-w-full truncate text-left font-mono text-sm after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent"
        >
          {row.title || row.command}
        </button>
      ),
    },
    { id: 'agent', header: t('execution.agent'), short: true, cell: (row) => row.agent_name },
    !hideServer && { id: 'server', header: t('execution.server'), short: true, cell: (row) => row.server_alias },
    { id: 'state', header: t('execution.status'), cell: (row) => <ExecutionStatus execution={row} /> },
    {
      id: 'time',
      header: t('execution.started'),
      align: 'right',
      short: true,
      cell: (row) => (row.state === 'running' ? <Elapsed since={row.started_at} /> : <Time value={row.started_at} />),
    },
  ]
  if (executions.some((execution) => execution.state === 'running')) {
    columns.push({
      id: 'stop',
      header: t('common.actions'),
      phone: 'corner',
      align: 'right',
      cell: (row) => (
        <RowControl>
          <StopExecution execution={row} />
        </RowControl>
      ),
    })
  }
  return (
    <>
      <DataTable
        label={label}
        columns={columns.filter((column) => column !== false)}
        rows={executions}
        rowKey={(row) => row.id}
      />
      {last && (
        <ExecutionPanel execution={last} open={open !== undefined} onClose={() => setOpenId(undefined)} />
      )}
    </>
  )
}

/** Facts and output of one operation, beside the list it was chosen from. */
export function ExecutionPanel({
  execution,
  open,
  onClose,
}: {
  execution: Execution
  open: boolean
  onClose: () => void
}) {
  const { t } = useTranslation()
  return (
    <SidePanel
      open={open}
      onOpenChange={onClose}
      title={t(`execution.kinds.${execution.kind}`)}
      description={<ExecutionStatus execution={execution} />}
      footer={execution.state === 'running' && !isStopping(execution) ? <StopExecution execution={execution} /> : undefined}
    >
      <ExecutionFacts execution={execution} />
      <div className="mt-6">
        <ExecutionOutputView key={execution.id} execution={execution} />
      </div>
    </SidePanel>
  )
}

export function ExecutionFacts({ execution }: { execution: Execution }) {
  const { t } = useTranslation()
  // Codes this dashboard has no words for are shown as they are.
  const reason = (code: string) =>
    code.startsWith('signal_')
      ? t('execution.reasons.signal', { signal: code.slice('signal_'.length) })
      : t(`execution.reasons.${code}` as 'execution.reason', { defaultValue: code })
  return (
    <div className="space-y-5">
      {isStopping(execution) && <Notice tone="warn">{t('execution.stoppingHint')}</Notice>}
      {execution.command.trim() && <CodeBlock code={execution.command} label={t('execution.request')} wrap />}
      <KeyValueList
        items={[
          [t('execution.agent'), execution.agent_name],
          [t('execution.server'), execution.server_alias],
          [t('execution.started'), <Time key="started" value={execution.started_at} full />],
          [
            t('execution.duration'),
            execution.finished_at === null ? (
              <Elapsed since={execution.started_at} />
            ) : (
              <Duration seconds={execution.finished_at - execution.started_at} />
            ),
          ],
          [t('execution.timeout'), <Duration key="timeout" seconds={execution.timeout} />],
          [t('execution.exitCode'), execution.exit_code === null ? null : String(execution.exit_code)],
          [t('execution.reason'), execution.reason && reason(execution.reason)],
          [t('execution.id'), execution.id],
        ]}
      />
    </div>
  )
}
