import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Route, Routes } from 'react-router'
import { queries } from '@/api/queries'
import { Can, useCan } from '@/app/session'
import { ModeBadge } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Time } from '@/components/ui/data'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable, RowLink } from '@/components/ui/table'
import { PolicyEdit, PolicyNew } from './policy-edit'

export default function PoliciesPage() {
  return (
    <Routes>
      <Route index element={<PolicyList />} />
      <Route path="new" element={<PolicyNew />} />
      <Route path=":id" element={<PolicyEdit />} />
    </Routes>
  )
}

function PolicyList() {
  const { t } = useTranslation()
  const policies = useQuery(queries.policies())
  const canEdit = useCan('admin')
  const add = (
    <Button variant="primary" asChild icon={<Plus className="size-4" aria-hidden />}>
      <Link to="/policies/new">{t('policy.add')}</Link>
    </Button>
  )
  return (
    <>
      <PageHeader title={t('nav.policies')} description={t('policy.description')} actions={<Can role="admin">{add}</Can>} />
      <QueryView query={policies}>
        {(data) =>
          data.length ? (
            <DataTable
              label={t('nav.policies')}
              rows={data}
              rowKey={(row) => row.id}
              columns={[
                {
                  id: 'name',
                  header: t('policy.name'),
                  phone: 'title',
                  cell: (row) => (
                    <>
                      <RowLink to={`/policies/${row.id}`}>{row.name}</RowLink>
                      {row.description && <span className="block text-sm text-ink-3">{row.description}</span>}
                    </>
                  ),
                },
                { id: 'mode', header: t('server.mode'), phone: 'corner', cell: (row) => <ModeBadge mode={row.mode} /> },
                {
                  id: 'approval',
                  header: t('policy.approval'),
                  cell: (row) =>
                    row.rules.require_approval?.length
                      ? row.rules.require_approval.map((item) => t(`approval.operations.${item}`)).join(', ')
                      : t('policy.noApproval'),
                },
                { id: 'used', header: t('policy.usedBy'), cell: (row) => t('policy.grantCount', { count: row.grants }) },
                {
                  id: 'updated',
                  header: t('server.updatedAt'),
                  align: 'right',
                  short: true,
                  cell: (row) => <Time value={row.updated_at} />,
                },
              ]}
            />
          ) : (
            <EmptyState title={t('policy.empty')} action={canEdit && add}>
              {t(canEdit ? 'policy.emptyHint' : 'common.askAdmin')}
            </EmptyState>
          )
        }
      </QueryView>
    </>
  )
}
