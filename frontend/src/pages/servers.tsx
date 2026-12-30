import { useQuery } from '@tanstack/react-query'
import { Plus, Search } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { queries } from '@/api/queries'
import type { Server } from '@/api/types'
import { Can, useCan } from '@/app/session'
import { EnvironmentBadge, TestStatus, useEnvironmentName } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Time } from '@/components/ui/data'
import { Input, Select } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { Badge } from '@/components/ui/status'
import { DataTable, RowLink } from '@/components/ui/table'
import { LinkTabs } from '@/components/ui/tabs'

export function ServerTabs() {
  const { t } = useTranslation()
  return (
    <LinkTabs
      label={t('nav.servers')}
      tabs={[
        { to: '/servers', label: t('server.all'), end: true },
        { to: '/servers/groups', label: t('server.groups') },
      ]}
    />
  )
}

function AddServer() {
  const { t } = useTranslation()
  return (
    <Button variant="primary" asChild icon={<Plus className="size-4" aria-hidden />}>
      <Link to="/servers/new">{t('server.add')}</Link>
    </Button>
  )
}

const FILTERS = ['environment', 'group', 'tag'] as const

export default function ServersPage() {
  const { t } = useTranslation()
  const servers = useQuery(queries.servers())
  return (
    <>
      <PageHeader
        title={t('nav.servers')}
        description={t('server.listDescription')}
        actions={
          <Can role="admin">
            <AddServer />
          </Can>
        }
      />
      <ServerTabs />
      <QueryView query={servers}>{(data) => (data.length ? <ServerList servers={data} /> : <NoServers />)}</QueryView>
    </>
  )
}

function NoServers() {
  const { t } = useTranslation()
  const canAdd = useCan('admin')
  return (
    <EmptyState title={t('server.empty')} action={canAdd && <AddServer />}>
      {t(canAdd ? 'server.emptyHint' : 'common.askAdmin')}
    </EmptyState>
  )
}

function ServerList({ servers }: { servers: Server[] }) {
  const { t } = useTranslation()
  const environmentName = useEnvironmentName()
  // Filters live in the address, so a filtered list can be shared and survives going back.
  const [search, setSearch] = useSearchParams()
  const get = (key: string) => search.get(key) ?? ''
  const put = (key: string, value: string) =>
    setSearch(
      (current) => {
        if (value) current.set(key, value)
        else current.delete(key)
        return current
      },
      { replace: true },
    )

  const options = {
    environment: [...new Set(servers.map((server) => server.environment))].sort().map((id) => ({ id, name: environmentName(id) })),
    group: [...new Map(servers.flatMap((server) => server.groups).map((group) => [group.id, group])).values()].sort((a, b) =>
      a.name.localeCompare(b.name),
    ),
    tag: [...new Set(servers.flatMap((server) => server.tags))].sort().map((id) => ({ id, name: id })),
  }
  const words = get('q').toLowerCase().split(/\s+/).filter(Boolean)
  const shown = servers.filter((server) => {
    const text = [server.alias, server.name, server.host, server.username, server.description, ...server.tags].join(' ').toLowerCase()
    return (
      words.every((word) => text.includes(word)) &&
      (!get('environment') || server.environment === get('environment')) &&
      (!get('group') || server.groups.some((group) => group.id === get('group'))) &&
      (!get('tag') || server.tags.includes(get('tag')))
    )
  })
  const filtered = words.length > 0 || FILTERS.some((key) => get(key))

  return (
    <>
      <div role="search" className="mb-4 grid grid-cols-2 gap-2 md:flex md:flex-wrap md:items-center">
        <span className="relative col-span-2 block md:w-72">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <Input
            type="search"
            className="pl-8"
            aria-label={t('server.search')}
            placeholder={t('server.search')}
            value={get('q')}
            onChange={(event) => put('q', event.target.value)}
          />
        </span>
        {FILTERS.map(
          (key) =>
            options[key].length > 0 && (
              <Select key={key} aria-label={t(`server.filter.${key}`)} value={get(key)} onChange={(event) => put(key, event.target.value)} className="md:w-44">
                <option value="">{t(`server.filter.any_${key}`)}</option>
                {options[key].map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.name}
                  </option>
                ))}
              </Select>
            ),
        )}
        {filtered && (
          <Button variant="quiet" onClick={() => setSearch({}, { replace: true })}>
            {t('common.clearFilters')}
          </Button>
        )}
      </div>
      <p role="status" className="sr-only">
        {t('server.count', { count: shown.length })}
      </p>
      {shown.length === 0 ? (
        <EmptyState title={t('common.noMatches')}>{t('server.noMatchesHint')}</EmptyState>
      ) : (
        <DataTable
          label={t('nav.servers')}
          rows={shown}
          rowKey={(row) => row.id}
          columns={[
            {
              id: 'server',
              header: t('server.one'),
              phone: 'title',
              cell: (row) => (
                <>
                  <RowLink to={`/servers/${row.id}`}>{row.alias}</RowLink>
                  <span className="block text-sm text-ink-3">{row.name}</span>
                </>
              ),
            },
            {
              id: 'environment',
              header: t('server.environment'),
              phone: 'corner',
              cell: (row) => <EnvironmentBadge value={row.environment} />,
            },
            {
              id: 'address',
              header: t('server.address'),
              cell: (row) => (
                <span className="font-mono text-sm">
                  {row.username}@{row.host}
                  {row.port !== 22 && `:${row.port}`}
                </span>
              ),
            },
            { id: 'vpn', header: t('server.network'), cell: (row) => row.vpn?.name ?? t('server.direct') },
            {
              id: 'tags',
              header: t('server.groupsAndTags'),
              show: 'wide',
              cell: (row) =>
                row.groups.length || row.tags.length ? (
                  <span className="flex flex-wrap items-center gap-1">
                    {row.groups.map((group) => group.name).join(', ')}
                    {row.tags.map((tag) => (
                      <Badge key={tag}>{tag}</Badge>
                    ))}
                  </span>
                ) : (
                  '–'
                ),
            },
            {
              id: 'test',
              header: t('server.lastTest'),
              cell: (row) => (
                <span className="flex flex-wrap items-center gap-x-2">
                  <TestStatus test={row.last_test} />
                  {row.last_test && (
                    <span className="text-sm text-ink-3">
                      <Time value={row.last_test.at} />
                    </span>
                  )}
                </span>
              ),
            },
          ]}
        />
      )}
    </>
  )
}
