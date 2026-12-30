import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Route, Routes, useNavigate } from 'react-router'
import { queries } from '@/api/queries'
import { Can, useCan } from '@/app/session'
import { AgentFormDialog } from '@/components/agent-form'
import { AgentStatus, activeTokens } from '@/components/agent-status'
import { Button } from '@/components/ui/button'
import { Time } from '@/components/ui/data'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable, RowLink } from '@/components/ui/table'
import { useNow } from '@/lib/use-now'
import AgentDetail from './agent-detail'

export default function AgentsPage() {
  return (
    <Routes>
      <Route index element={<AgentList />} />
      <Route path=":id" element={<AgentDetail />} />
    </Routes>
  )
}

function AgentList() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const agents = useQuery(queries.agents())
  const canEdit = useCan('admin')
  const now = useNow()
  const [adding, setAdding] = useState(false)
  const add = (
    <Button variant="primary" onClick={() => setAdding(true)} icon={<Plus className="size-4" aria-hidden />}>
      {t('agent.add')}
    </Button>
  )
  return (
    <>
      <PageHeader title={t('nav.agents')} description={t('agent.description')} actions={<Can role="admin">{add}</Can>} />
      <QueryView query={agents}>
        {(data) =>
          data.length ? (
            <DataTable
              label={t('nav.agents')}
              rows={data}
              rowKey={(row) => row.id}
              columns={[
                {
                  id: 'name',
                  header: t('agent.name'),
                  phone: 'title',
                  cell: (row) => (
                    <>
                      <RowLink to={`/agents/${row.id}`}>{row.name}</RowLink>
                      {row.description && <span className="block text-sm text-ink-3">{row.description}</span>}
                    </>
                  ),
                },
                { id: 'state', header: t('execution.status'), phone: 'corner', cell: (row) => <AgentStatus agent={row} /> },
                { id: 'grants', header: t('agent.grants'), cell: (row) => t('agent.grantCount', { count: row.grants }) },
                { id: 'tokens', header: t('agent.activeTokens'), cell: (row) => activeTokens(row, now).length },
                { id: 'running', header: t('agent.running'), cell: (row) => row.running },
                {
                  id: 'seen',
                  header: t('agent.lastUsed'),
                  align: 'right',
                  short: true,
                  cell: (row) => (row.last_seen_at ? <Time value={row.last_seen_at} /> : t('server.never')),
                },
              ]}
            />
          ) : (
            <EmptyState title={t('agent.empty')} action={canEdit && add}>
              {t(canEdit ? 'agent.emptyHint' : 'common.askAdmin')}
            </EmptyState>
          )
        }
      </QueryView>
      <AgentFormDialog
        open={adding}
        onClose={() => setAdding(false)}
        onSaved={(agent) => void navigate(`/agents/${agent.id}`)}
      />
    </>
  )
}
