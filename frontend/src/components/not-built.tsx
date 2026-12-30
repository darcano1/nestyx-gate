import { useTranslation } from 'react-i18next'
import { PageHeader } from './ui/page'
import { EmptyState } from './ui/state'

/** Stands in for a page that does not exist yet. Delete this file together with its last use. */
export function NotBuilt({ page }: { page: 'credentials' | 'agents' | 'policies' | 'workflows' | 'sessions' | 'jobs' | 'audit' | 'settings' }) {
  const { t } = useTranslation()
  return (
    <>
      <PageHeader title={t(`nav.${page}`)} />
      <EmptyState title={t('notBuilt.title')}>{t('notBuilt.hint')}</EmptyState>
    </>
  )
}
