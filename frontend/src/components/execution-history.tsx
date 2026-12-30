import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Execution } from '@/api/types'
import { ExecutionPanel, ExecutionTable } from './executions'
import { Button } from './ui/button'
import { Select } from './ui/input'
import { Section } from './ui/page'
import { EmptyState, ErrorState, ListSkeleton, QueryView } from './ui/state'

const STATES = ['running', 'succeeded', 'failed', 'timed_out', 'cancelled', 'lost'] as const
type Kind = Execution['kind']
const PAGE = 50

/** Running first, then the past in pages. Filters and the opened item live in the address. */
export function ExecutionHistory({
  kinds,
  emptyTitle,
  emptyHint,
}: {
  kinds: Kind[]
  emptyTitle: string
  emptyHint: string
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useSearchParams()
  const get = (key: string) => search.get(key) ?? ''
  const put = (key: string, value: string) => {
    // From the address bar: it is already current when the next change comes before the next render.
    const next = new URLSearchParams(window.location.search)
    if (value) next.set(key, value)
    else next.delete(key)
    setSearch(next, { replace: true, preventScrollReset: true })
  }

  const agents = useQuery(queries.agents())
  const servers = useQuery(queries.servers())
  const state = STATES.find((item) => item === get('state'))
  const kind = kinds.find((item) => item === get('kind'))
  const agent = get('agent')
  const server = get('server')
  const filter = {
    kind: kind ? [kind] : kinds,
    agent_id: agent || undefined,
    server_id: server || undefined,
  }
  const showRunning = !state || state === 'running'
  const showPast = state !== 'running'

  const running = useQuery({ ...queries.executions({ ...filter, state: 'running', limit: 200 }), enabled: showRunning })
  const past = useInfiniteQuery({
    queryKey: ['executions', 'pages', { ...filter, state }],
    queryFn: ({ pageParam }) =>
      api.get('/api/executions', { query: { ...filter, state, before: pageParam, limit: PAGE } }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (page) => page.next_before ?? undefined,
    enabled: showPast,
  })
  const pastItems = past.data?.pages.flatMap((page) => page.items).filter((item) => item.state !== 'running') ?? []
  const runningItems = running.data?.items ?? []
  const filtered = Boolean(state || kind || agent || server)

  const selected = get('run')
  const listed = [...(showRunning ? runningItems : []), ...pastItems].find((item) => item.id === selected)
  const fetched = useQuery({ ...queries.execution(selected), enabled: selected !== '' && !listed })
  // The panel keeps its content while it closes, and while an item that just finished has left
  // one list and not yet reached the other.
  const [last, setLast] = useState<Execution>()
  const open = selected ? (listed ?? fetched.data ?? (last?.id === selected ? last : undefined)) : undefined
  if (open && open !== last) setLast(open)

  const loaded = (!showRunning || running.data) && (!showPast || past.data)
  const nothing = loaded && (!showRunning || !runningItems.length) && (!showPast || (!pastItems.length && !past.hasNextPage))

  return (
    <>
      <div role="search" className="mb-4 grid grid-cols-2 gap-2 md:flex md:flex-wrap md:items-center">
        <Select aria-label={t('execution.filter.state')} value={state ?? ''} onChange={(e) => put('state', e.target.value)} className="md:w-44">
          <option value="">{t('execution.filter.anyState')}</option>
          {STATES.map((item) => (
            <option key={item} value={item}>
              {t(`execution.state.${item}`)}
            </option>
          ))}
        </Select>
        {kinds.length > 1 && (
          <Select aria-label={t('execution.kind')} value={kind ?? ''} onChange={(e) => put('kind', e.target.value)} className="md:w-44">
            <option value="">{t('execution.filter.anyKind')}</option>
            {kinds.map((item) => (
              <option key={item} value={item}>
                {t(`execution.kinds.${item}`)}
              </option>
            ))}
          </Select>
        )}
        <Select aria-label={t('execution.agent')} value={agent} onChange={(e) => put('agent', e.target.value)} className="md:w-44">
          <option value="">{t('execution.filter.anyAgent')}</option>
          {agents.data?.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
        <Select aria-label={t('execution.server')} value={server} onChange={(e) => put('server', e.target.value)} className="md:w-44">
          <option value="">{t('execution.filter.anyServer')}</option>
          {servers.data?.map((item) => (
            <option key={item.id} value={item.id}>
              {item.alias}
            </option>
          ))}
        </Select>
        {filtered && (
          <Button variant="quiet" onClick={() => setSearch({}, { replace: true, preventScrollReset: true })}>
            {t('common.clearFilters')}
          </Button>
        )}
      </div>
      <p role="status" className="sr-only">
        {loaded ? t('execution.runningCount', { count: showRunning ? runningItems.length : 0 }) : ''}
      </p>
      {nothing ? (
        <EmptyState title={filtered ? t('common.noMatches') : emptyTitle}>
          {filtered ? t('execution.filter.noMatchesHint') : emptyHint}
        </EmptyState>
      ) : (
        <>
          {showRunning && (running.data === undefined || runningItems.length > 0) && (
            <Section title={t('overview.running')}>
              <QueryView query={running}>
                {({ items }) => (
                  <ExecutionTable label={t('overview.running')} executions={items} onSelect={(id) => put('run', id)} />
                )}
              </QueryView>
            </Section>
          )}
          {showPast && (
            <Section title={t('execution.finished')}>
              {past.data === undefined ? (
                past.error ? (
                  <ErrorState error={past.error} onRetry={() => void past.refetch()} />
                ) : (
                  <ListSkeleton />
                )
              ) : (
                <>
                  {pastItems.length > 0 ? (
                    <ExecutionTable label={t('execution.finished')} executions={pastItems} onSelect={(id) => put('run', id)} />
                  ) : (
                    <p className="border-y border-line px-2 py-4 text-ink-2">{t('execution.noneFinished')}</p>
                  )}
                  {past.hasNextPage && (
                    <Button className="mt-3" busy={past.isFetchingNextPage} onClick={() => void past.fetchNextPage()}>
                      {t('execution.older')}
                    </Button>
                  )}
                </>
              )}
            </Section>
          )}
        </>
      )}
      {fetched.error && selected && !listed && <ErrorState error={fetched.error} />}
      {last && <ExecutionPanel execution={open ?? last} open={open !== undefined} onClose={() => put('run', '')} />}
    </>
  )
}
