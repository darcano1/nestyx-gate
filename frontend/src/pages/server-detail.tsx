import { useQuery } from '@tanstack/react-query'
import { Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Server } from '@/api/types'
import { Can } from '@/app/session'
import { ExecutionTable } from '@/components/executions'
import { HostKeyList } from '@/components/host-keys'
import { EnvironmentBadge, ModeBadge } from '@/components/states'
import { TestButton, TestSummary, useServerTest } from '@/components/test-connection'
import { Button } from '@/components/ui/button'
import { KeyValueList, Mono, Time } from '@/components/ui/data'
import { ConfirmDialog } from '@/components/ui/dialog'
import { PageHeader, Section, Split } from '@/components/ui/page'
import { QueryView } from '@/components/ui/state'
import { Badge } from '@/components/ui/status'
import { DataTable } from '@/components/ui/table'
import { useAction } from '@/lib/use-action'

const PLATFORM = { linux: 'Linux', macos: 'macOS', windows: 'Windows' }

export default function ServerDetailPage() {
  const { id = '' } = useParams()
  const [deleting, setDeleting] = useState(false)
  // Paused while deleting: the live event arrives before this page is gone.
  const server = useQuery({ ...queries.server(id), enabled: !deleting })
  return <QueryView query={server}>{(data) => <Detail server={data} onDeleting={setDeleting} />}</QueryView>
}

function Detail({ server, onDeleting }: { server: Server; onDeleting: (deleting: boolean) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [deleting, setDeleting] = useState(false)
  const test = useServerTest(server)
  const remove = useAction({
    action: async () => {
      onDeleting(true)
      try {
        return await api.delete('/api/servers/{server_id}', { path: { server_id: server.id } })
      } catch (error) {
        onDeleting(false)
        throw error
      }
    },
    success: t('server.deleted', { name: server.alias }),
    refresh: ['servers', 'groups', 'vpns', 'credentials', 'grants', 'overview'],
    onDone: () => navigate('/servers'),
  })
  return (
    <>
      <PageHeader
        title={server.alias}
        description={server.description || server.name}
        meta={<EnvironmentBadge value={server.environment} />}
        back={{ to: '/servers', label: t('nav.servers') }}
        actions={
          <>
            <Can role="operator">
              <TestButton test={test} />
            </Can>
            <Can role="admin">
              <Button asChild icon={<Pencil className="size-4" aria-hidden />}>
                <Link to={`/servers/${server.id}/edit`}>{t('common.edit')}</Link>
              </Button>
              <Button variant="danger-outline" onClick={() => setDeleting(true)} icon={<Trash2 className="size-4" aria-hidden />}>
                {t('common.delete')}
              </Button>
            </Can>
          </>
        }
      />
      <Split
        main={
          <>
            <Section title={t('server.connection')}>
              <TestSummary test={server.last_test} />
              <KeyValueList
                className="mt-4"
                items={[
                  [t('server.address'), <Mono key="address" copy>{`${server.username}@${server.host}:${server.port}`}</Mono>],
                  [
                    t('server.network'),
                    server.vpn ? (
                      <Link className="link" to={`/connections/${server.vpn.id}`}>
                        {server.vpn.name}
                      </Link>
                    ) : (
                      t('server.direct')
                    ),
                  ],
                  [t('server.auth'), server.credential ? t('server.keyNamed', { name: server.credential.name }) : t('server.passwordStored')],
                  [t('server.platform'), PLATFORM[server.platform]],
                  [t('server.sshVersion'), server.last_test?.server_version && <Mono>{server.last_test.server_version}</Mono>],
                  [t('server.shell'), server.login_shell && t('server.loginShell')],
                ]}
              />
            </Section>
            <Section title={t('server.hostKeys')}>
              <HostKeyList keys={server.host_keys} />
            </Section>
            <Access server={server} />
            <Activity server={server} />
          </>
        }
        aside={<Context server={server} />}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t('server.deleteTitle', { name: server.alias })}
        description={t('server.deleteHint')}
        action={t('server.delete')}
        typed={server.alias}
        onConfirm={() => remove.run(undefined)}
      />
    </>
  )
}

/** Which agents reach this server: directly or through one of its groups. */
function Access({ server }: { server: Server }) {
  const { t } = useTranslation()
  const grants = useQuery(queries.grants())
  return (
    <Section title={t('server.access')}>
      <QueryView query={grants}>
        {(data) => {
          const rows = data.filter(
            (grant) => grant.server?.id === server.id || server.groups.some((group) => group.id === grant.group?.id),
          )
          if (!rows.length) {
            return <p className="border-y border-line px-2 py-4 text-ink-2">{t('server.noAccess')}</p>
          }
          return (
            <DataTable
              label={t('server.access')}
              rows={rows}
              rowKey={(row) => row.id}
              columns={[
                { id: 'agent', header: t('execution.agent'), phone: 'title', cell: (row) => <span className="font-medium">{row.agent.name}</span> },
                { id: 'policy', header: t('server.policy'), cell: (row) => row.policy.name },
                { id: 'mode', header: t('server.mode'), phone: 'corner', cell: (row) => <ModeBadge mode={row.mode} /> },
                {
                  id: 'through',
                  header: t('server.through'),
                  cell: (row) => (row.group ? t('server.throughGroup', { name: row.group.name }) : t('server.throughServer')),
                },
                { id: 'expires', header: t('server.accessEnds'), cell: (row) => (row.expires_at ? <Time value={row.expires_at} /> : t('server.never')) },
              ]}
            />
          )
        }}
      </QueryView>
    </Section>
  )
}

function Activity({ server }: { server: Server }) {
  const { t } = useTranslation()
  const executions = useQuery(queries.executions({ server_id: server.id, limit: 10 }))
  return (
    <Section title={t('overview.recent')}>
      <QueryView query={executions}>
        {({ items }) =>
          items.length ? (
            <ExecutionTable label={t('overview.recent')} executions={items} hideServer />
          ) : (
            <p className="border-y border-line px-2 py-4 text-ink-2">{t('server.noActivity')}</p>
          )
        }
      </QueryView>
    </Section>
  )
}

function Context({ server }: { server: Server }) {
  const { t } = useTranslation()
  const entries = (items: { path: string; description?: string; url?: string; branch?: string }[]) => (
    <ul className="divide-y divide-line border-y border-line">
      {items.map((item, index) => (
        <li key={index} className="py-2 [overflow-wrap:anywhere]">
          <Mono>{item.path}</Mono>
          {item.url && (
            <span className="block text-sm text-ink-2">
              {item.url}
              {item.branch && ` (${item.branch})`}
            </span>
          )}
          {item.description && <span className="block text-ink-2">{item.description}</span>}
        </li>
      ))}
    </ul>
  )
  return (
    <>
      <Section title={t('server.details')}>
        <KeyValueList
          className="border-t border-line pt-3"
          items={[
            [t('server.name'), server.name],
            [t('server.groups'), server.groups.map((group) => group.name).join(', ')],
            [
              t('server.tags'),
              server.tags.length > 0 && (
                <span className="flex flex-wrap gap-1">
                  {server.tags.map((tag) => (
                    <Badge key={tag}>{tag}</Badge>
                  ))}
                </span>
              ),
            ],
            [t('server.createdAt'), <Time key="created" value={server.created_at} />],
            [t('server.updatedAt'), <Time key="updated" value={server.updated_at} />],
          ]}
        />
      </Section>
      {server.directories.length > 0 && <Section title={t('server.directories')}>{entries(server.directories)}</Section>}
      {server.repositories.length > 0 && <Section title={t('server.repositories')}>{entries(server.repositories)}</Section>}
      {server.deployment_notes && (
        <Section title={t('server.notes')}>
          <p className="border-t border-line pt-3 whitespace-pre-wrap [overflow-wrap:anywhere]">{server.deployment_notes}</p>
        </Section>
      )}
    </>
  )
}
