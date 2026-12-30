import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import type { Execution } from '@/api/types'
import { useCan } from '@/app/session'
import { useAction } from '@/lib/use-action'
import { ExecutionStatus } from './states'
import { Button } from './ui/button'
import { CodeBlock, Duration, Elapsed, KeyValueList, Time } from './ui/data'
import { SidePanel } from './ui/dialog'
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
  if (!canStop || execution.state !== 'running') return null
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
}: {
  label: string
  executions: Execution[]
  hideServer?: boolean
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
          onClick={() => setOpenId(row.id)}
          className="block max-w-full truncate text-left font-mono text-sm after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent"
        >
          {row.title || row.command}
        </button>
      ),
    },
    { id: 'agent', header: t('execution.agent'), short: true, cell: (row) => row.agent_name },
    !hideServer && { id: 'server', header: t('execution.server'), short: true, cell: (row) => row.server_alias },
    { id: 'state', header: t('execution.status'), cell: (row) => <ExecutionStatus state={row.state} /> },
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
        <SidePanel
          open={open !== undefined}
          onOpenChange={() => setOpenId(undefined)}
          title={t(`execution.kinds.${last.kind}`)}
          description={<ExecutionStatus state={last.state} />}
          footer={last.state === 'running' ? <StopExecution execution={last} /> : undefined}
        >
          <ExecutionFacts execution={last} />
        </SidePanel>
      )}
    </>
  )
}

export function ExecutionFacts({ execution }: { execution: Execution }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-5">
      <CodeBlock code={execution.command} label={t('execution.request')} wrap />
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
          [t('execution.reason'), execution.reason],
          [t('execution.id'), execution.id],
        ]}
      />
    </div>
  )
}
