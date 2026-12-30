import { useTranslation } from 'react-i18next'
import { ExecutionHistory } from '@/components/execution-history'
import { PageHeader } from '@/components/ui/page'

export default function SessionsPage() {
  const { t } = useTranslation()
  return (
    <>
      <PageHeader title={t('nav.sessions')} description={t('sessions.description')} />
      <ExecutionHistory kinds={['session']} emptyTitle={t('sessions.empty')} emptyHint={t('sessions.emptyHint')} />
    </>
  )
}
