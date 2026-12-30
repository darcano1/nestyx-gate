import { useTranslation } from 'react-i18next'
import { Navigate, Route, Routes, useParams } from 'react-router'
import { ExecutionHistory } from '@/components/execution-history'
import { PageHeader } from '@/components/ui/page'

/** `/jobs/<id>` is the same list with that item opened. */
function Linked() {
  const { id = '' } = useParams()
  return <Navigate to={`/jobs?run=${encodeURIComponent(id)}`} replace />
}

export default function JobsPage() {
  const { t } = useTranslation()
  return (
    <Routes>
      <Route
        index
        element={
          <>
            <PageHeader title={t('nav.jobs')} description={t('jobs.description')} />
            <ExecutionHistory kinds={['command', 'diagnostic', 'job', 'workflow']} emptyTitle={t('jobs.empty')} emptyHint={t('jobs.emptyHint')} />
          </>
        }
      />
      <Route path=":id" element={<Linked />} />
    </Routes>
  )
}
