import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { queries } from '@/api/queries'
import type { VpnFacts } from '@/api/types'
import { Can, useCan } from '@/app/session'
import { VpnStatus } from '@/components/states'
import { VPN_KIND, VpnToggle } from '@/components/vpn-toggle'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable, RowControl, RowLink } from '@/components/ui/table'

export default function ConnectionsPage() {
  const { t } = useTranslation()
  const vpns = useQuery(queries.vpns())
  const canEdit = useCan('admin')
  const canConnect = useCan('operator')
  const add = (
    <Button variant="primary" asChild icon={<Plus className="size-4" aria-hidden />}>
      <Link to="/connections/new">{t('vpn.import.title')}</Link>
    </Button>
  )
  return (
    <>
      <PageHeader title={t('nav.connections')} description={t('vpn.listDescription')} actions={<Can role="admin">{add}</Can>} />
      <QueryView query={vpns}>
        {(data) =>
          data.length ? (
            <DataTable
              label={t('nav.connections')}
              rows={data}
              rowKey={(row) => row.id}
              columns={[
                {
                  id: 'name',
                  header: t('vpn.name'),
                  phone: 'title',
                  cell: (row) => (
                    <>
                      <RowLink to={`/connections/${row.id}`}>{row.name}</RowLink>
                      {row.description && <span className="block text-sm text-ink-3">{row.description}</span>}
                    </>
                  ),
                },
                { id: 'state', header: t('vpn.status'), cell: (row) => <VpnStatus state={row.status.state} /> },
                { id: 'kind', header: t('vpn.kind'), cell: (row) => VPN_KIND[row.kind] },
                {
                  id: 'endpoint',
                  header: t('vpn.endpoint'),
                  show: 'wide',
                  cell: (row) => <span className="font-mono text-sm">{(row.public as VpnFacts).endpoints?.join(', ') ?? '–'}</span>,
                },
                {
                  id: 'servers',
                  header: t('nav.servers'),
                  cell: (row) => row.servers.map((server) => server.name).join(', ') || '–',
                },
                ...(canConnect
                  ? [
                      {
                        id: 'actions',
                        header: t('common.actions'),
                        phone: 'corner' as const,
                        align: 'right' as const,
                        cell: (row: (typeof data)[number]) => (
                          <RowControl>
                            <VpnToggle vpn={row} />
                          </RowControl>
                        ),
                      },
                    ]
                  : []),
              ]}
            />
          ) : (
            <EmptyState title={t('vpn.empty')} action={canEdit && add}>
              {t(canEdit ? 'vpn.emptyHint' : 'common.askAdmin')}
            </EmptyState>
          )
        }
      </QueryView>
    </>
  )
}
