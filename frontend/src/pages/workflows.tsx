import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Route, Routes } from 'react-router'
import { queries } from '@/api/queries'
import { Can, useCan } from '@/app/session'
import { ExecutionStatus } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Time } from '@/components/ui/data'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable, RowControl, RowLink } from '@/components/ui/table'
import { WorkflowEdit, WorkflowNew } from './workflow-edit'

export default function WorkflowsPage() {
  return (
    <Routes>
      <Route index element={<WorkflowList />} />
      <Route path="new" element={<WorkflowNew />} />
      <Route path=":id" element={<WorkflowEdit />} />
    </Routes>
  )
}

function WorkflowList() {
  const { t } = useTranslation()
  const workflows = useQuery(queries.workflows())
  const runs = useQuery(queries.executions({ kind: ['workflow'], limit: 200 }))
  const canEdit = useCan('admin')
  const add = (
    <Button variant="primary" asChild icon={<Plus className="size-4" aria-hidden />}>
      <Link to="/workflows/new">{t('workflow.add')}</Link>
    </Button>
  )
  return (
    <>
      <PageHeader title={t('nav.workflows')} description={t('workflow.description')} actions={<Can role="admin">{add}</Can>} />
      <QueryView query={workflows}>
        {(data) =>
          data.length ? (
            <DataTable
              label={t('nav.workflows')}
              rows={data}
              rowKey={(row) => row.id}
              columns={[
                {
                  id: 'name',
                  header: t('workflow.name'),
                  phone: 'title',
                  cell: (row) => (
                    <>
                      <RowLink to={`/workflows/${row.id}`}>{row.name}</RowLink>
                      {row.description && <span className="block text-sm text-ink-3">{row.description}</span>}
                    </>
                  ),
                },
                {
                  id: 'servers',
                  header: t('nav.servers'),
                  cell: (row) =>
                    row.servers.length ? row.servers.map((server) => server.name).join(', ') : t('workflow.noServers'),
                },
                { id: 'steps', header: t('workflow.steps'), cell: (row) => row.steps.length },
                {
                  id: 'run',
                  header: t('workflow.lastRun'),
                  cell: (row) => {
                    const run = runs.data?.items.find((item) => item.workflow_id === row.id)
                    if (!run) return <span className="text-ink-3">{runs.data ? t('workflow.noRun') : '…'}</span>
                    return (
                      <RowControl>
                        <Link className="inline-flex min-h-6 items-center gap-2 underline-offset-4 hover:underline" to={`/jobs?run=${run.id}`}>
                          <ExecutionStatus execution={run} />
                          <span className="text-sm text-ink-3">
                            <Time value={run.started_at} />
                          </span>
                        </Link>
                      </RowControl>
                    )
                  },
                },
                {
                  id: 'updated',
                  header: t('server.updatedAt'),
                  align: 'right',
                  show: 'wide',
                  short: true,
                  cell: (row) => <Time value={row.updated_at} />,
                },
              ]}
            />
          ) : (
            <EmptyState title={t('workflow.empty')} action={canEdit && add}>
              {t(canEdit ? 'workflow.emptyHint' : 'common.askAdmin')}
            </EmptyState>
          )
        }
      </QueryView>
    </>
  )
}
