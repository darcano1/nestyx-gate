import { useQuery } from '@tanstack/react-query'
import { Plus, Trash2, Upload } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Credential } from '@/api/types'
import { Can, useCan } from '@/app/session'
import { CredentialDialog } from '@/components/credential-dialog'
import { Button } from '@/components/ui/button'
import { CodeBlock, KeyValueList, Mono, Time } from '@/components/ui/data'
import { ConfirmDialog, SidePanel } from '@/components/ui/dialog'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable } from '@/components/ui/table'
import { useAction } from '@/lib/use-action'

export default function CredentialsPage() {
  const { t } = useTranslation()
  const credentials = useQuery(queries.credentials())
  const canEdit = useCan('admin')
  const [creating, setCreating] = useState<'generate' | 'import' | null>(null)
  const [search, setSearch] = useSearchParams()
  const select = (id: string) => setSearch(id ? { key: id } : {}, { replace: true, preventScrollReset: true })
  const selected = credentials.data?.find((item) => item.id === search.get('key'))
  const [last, setLast] = useState<Credential>()
  if (selected && selected !== last) setLast(selected)

  const actions = (
    <>
      <Button onClick={() => setCreating('import')} icon={<Upload className="size-4" aria-hidden />}>
        {t('credential.import.open')}
      </Button>
      <Button variant="primary" onClick={() => setCreating('generate')} icon={<Plus className="size-4" aria-hidden />}>
        {t('credential.generate.open')}
      </Button>
    </>
  )
  return (
    <>
      <PageHeader
        title={t('nav.credentials')}
        description={t('credential.description')}
        actions={<Can role="admin">{actions}</Can>}
      />
      <QueryView query={credentials}>
        {(data) =>
          data.length ? (
            <DataTable
              label={t('nav.credentials')}
              rows={data}
              rowKey={(row) => row.id}
              columns={[
                {
                  id: 'name',
                  header: t('credential.name'),
                  phone: 'title',
                  cell: (row) => (
                    <button
                      type="button"
                      onClick={() => select(row.id)}
                      className="text-left font-medium [overflow-wrap:anywhere] after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent"
                    >
                      {row.name}
                    </button>
                  ),
                },
                { id: 'type', header: t('credential.type'), cell: (row) => <Mono>{row.algorithm}</Mono> },
                {
                  id: 'fingerprint',
                  header: t('credential.fingerprint'),
                  show: 'wide',
                  cell: (row) => <Mono>{row.fingerprint}</Mono>,
                },
                {
                  id: 'servers',
                  header: t('credential.usedBy'),
                  cell: (row) =>
                    row.servers.length ? row.servers.map((server) => server.name).join(', ') : t('credential.unused'),
                },
                {
                  id: 'created',
                  header: t('credential.created'),
                  align: 'right',
                  short: true,
                  cell: (row) => <Time value={row.created_at} />,
                },
              ]}
            />
          ) : (
            <EmptyState title={t('credential.empty')} action={canEdit && actions}>
              {t(canEdit ? 'credential.emptyHint' : 'common.askAdmin')}
            </EmptyState>
          )
        }
      </QueryView>
      {last && (
        <KeyPanel credential={selected ?? last} open={selected !== undefined} onClose={() => select('')} />
      )}
      <CredentialDialog
        mode={creating}
        onClose={() => setCreating(null)}
        onCreated={(credential) => {
          setCreating(null)
          select(credential.id)
        }}
      />
    </>
  )
}

function KeyPanel({ credential, open, onClose }: { credential: Credential; open: boolean; onClose: () => void }) {
  const { t } = useTranslation()
  const [deleting, setDeleting] = useState(false)
  const inUse = credential.servers.length > 0
  const remove = useAction({
    action: () => api.delete('/api/credentials/{credential_id}', { path: { credential_id: credential.id } }),
    success: t('credential.deleted', { name: credential.name }),
    refresh: ['credentials'],
    onDone: onClose,
  })
  return (
    <SidePanel open={open} onOpenChange={onClose} title={credential.name} description={t('credential.writeOnly')}>
      <div className="space-y-6">
        <div>
          <CodeBlock code={credential.public_key} label={t('credential.publicKey')} wrap />
          <p className="mt-2 text-ink-2">{t('credential.installAny')}</p>
        </div>
        <KeyValueList
          items={[
            [t('credential.type'), <Mono key="type">{credential.algorithm}</Mono>],
            [t('credential.fingerprint'), <Mono key="fingerprint" copy>{credential.fingerprint}</Mono>],
            [t('credential.origin'), t(credential.generated ? 'credential.generated' : 'credential.imported')],
            [t('credential.created'), <Time key="created" value={credential.created_at} full />],
            [
              t('credential.usedBy'),
              inUse ? (
                <ul className="space-y-1">
                  {credential.servers.map((server) => (
                    <li key={server.id}>
                      <Link className="link" to={`/servers/${server.id}`}>
                        {server.name}
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                t('credential.unused')
              ),
            ],
          ]}
        />
        <Can role="admin">
          <div className="border-t border-line pt-4">
            {inUse && <p className="mb-3 text-ink-2">{t('credential.inUse')}</p>}
            <Button
              variant="danger-outline"
              disabled={inUse}
              onClick={() => setDeleting(true)}
              icon={<Trash2 className="size-4" aria-hidden />}
            >
              {t('credential.delete')}
            </Button>
          </div>
        </Can>
      </div>
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t('credential.deleteTitle', { name: credential.name })}
        description={t('credential.deleteHint')}
        action={t('credential.delete')}
        onConfirm={() => remove.run(undefined)}
      />
    </SidePanel>
  )
}
