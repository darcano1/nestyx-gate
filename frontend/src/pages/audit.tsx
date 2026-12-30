import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Download, Search, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api, download } from '@/api/client'
import { queries } from '@/api/queries'
import type { AuditCheck, AuditEntry } from '@/api/types'
import { useCan } from '@/app/session'
import { Button } from '@/components/ui/button'
import { CodeBlock, KeyValueList, Mono, Time } from '@/components/ui/data'
import { SidePanel } from '@/components/ui/dialog'
import { Input, Select } from '@/components/ui/input'
import { Notice } from '@/components/ui/notice'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, ErrorState, ListSkeleton } from '@/components/ui/state'
import { Status, type Tone } from '@/components/ui/status'
import { DataTable } from '@/components/ui/table'
import { absoluteTime } from '@/lib/format'
import { useAction } from '@/lib/use-action'

const ACTORS = ['user', 'agent', 'system'] as const
const OUTCOMES: Record<string, Tone> = {
  success: 'ok',
  succeeded: 'ok',
  approved: 'ok',
  denied: 'danger',
  blocked: 'danger',
  failure: 'danger',
  failed: 'danger',
  timed_out: 'danger',
  started: 'progress',
  pending: 'pending',
  cancelled: 'idle',
  lost: 'warn',
}
const PAGE = 50

function useActionName() {
  const { t, i18n } = useTranslation()
  return (action: string) => {
    if (action.startsWith('tool.')) return t('audit.tool', { tool: action.slice(5) })
    const key = `audit.actions.${action}`
    return i18n.exists(key) ? t(key as 'audit.title') : action
  }
}

function Outcome({ outcome }: { outcome: string }) {
  const { t, i18n } = useTranslation()
  const key = `audit.outcomes.${outcome}`
  const tone = OUTCOMES[outcome] ?? 'unknown'
  // "Started" is a fact of the past here: no turning symbol.
  return (
    <Status tone={tone === 'progress' ? 'idle' : tone}>
      {i18n.exists(key) ? t(key as 'audit.title') : outcome}
    </Status>
  )
}

export default function AuditPage() {
  const { t } = useTranslation()
  const [search, setSearch] = useSearchParams()
  const get = (name: string) => search.get(name) ?? ''
  const put = (changes: Record<string, string>) => {
    // From the address bar: it is already current when the next change comes before the next render.
    const next = new URLSearchParams(window.location.search)
    for (const [name, value] of Object.entries(changes)) {
      if (value) next.set(name, value)
      else next.delete(name)
    }
    setSearch(next, { replace: true, preventScrollReset: true })
  }
  const actionName = useActionName()
  const canExport = useCan('admin')
  const canVerify = useCan('operator')
  const filter = {
    q: get('q').slice(0, 200) || undefined,
    actor_type: get('actor') || undefined,
    outcome: get('outcome') || undefined,
    target_id: get('target') || undefined,
  }
  const filtered = Object.values(filter).some(Boolean)
  const audit = useInfiniteQuery({
    queryKey: ['audit', 'pages', filter],
    queryFn: ({ pageParam }) => api.get('/api/audit', { query: { ...filter, before: pageParam, limit: PAGE } }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (page) => page.next_before ?? undefined,
    placeholderData: keepPreviousData,
  })
  const items = audit.data?.pages.flatMap((page) => page.items) ?? []

  const seq = Number(get('entry')) || 0
  const listed = items.find((item) => item.seq === seq)
  const fetched = useQuery({ ...queries.audit({ before: seq + 1, limit: 1 }), enabled: seq > 0 && !listed })
  const open = listed ?? (seq ? fetched.data?.items.find((item) => item.seq === seq) : undefined)
  const [last, setLast] = useState<AuditEntry>()
  if (open && open !== last) setLast(open)

  const [check, setCheck] = useState<AuditCheck>()
  const verify = useAction({ action: () => api.get('/api/audit/verify'), onDone: setCheck })
  const exportCsv = useAction({
    action: () =>
      download(
        '/api/audit/export.csv',
        'nestyx-gate-audit.csv',
        new URLSearchParams(Object.entries(filter).filter((entry): entry is [string, string] => Boolean(entry[1]))).toString(),
      ),
    refresh: ['audit'],
  })

  return (
    <>
      <PageHeader
        title={t('nav.audit')}
        description={t('audit.description')}
        actions={
          <>
            {canVerify && (
              <Button busy={verify.pending} onClick={() => verify.start(undefined)} icon={<ShieldCheck className="size-4" aria-hidden />}>
                {t('audit.verify')}
              </Button>
            )}
            {canExport && (
              <Button busy={exportCsv.pending} onClick={() => exportCsv.start(undefined)} icon={<Download className="size-4" aria-hidden />}>
                {t('audit.export')}
              </Button>
            )}
          </>
        }
      />
      <div role="status">
        {check && (
          <Notice
            tone={check.ok ? 'info' : 'danger'}
            title={t(check.ok ? 'audit.intact' : 'audit.broken')}
            className="mb-4"
            action={
              <Button variant="quiet" onClick={() => setCheck(undefined)}>
                {t('common.dismiss')}
              </Button>
            }
          >
            {check.ok
              ? t('audit.intactHint', { count: check.checked })
              : t('audit.brokenHint', { seq: check.broken_at ?? 0, count: check.checked })}
          </Notice>
        )}
      </div>
      <div role="search" className="mb-4 grid grid-cols-2 gap-2 md:flex md:flex-wrap md:items-center">
        <span className="relative col-span-2 block md:w-72">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <Input
            type="search"
            className="pl-8"
            maxLength={200}
            aria-label={t('audit.search')}
            placeholder={t('audit.search')}
            value={get('q')}
            onChange={(event) => put({ q: event.target.value })}
          />
        </span>
        <Select aria-label={t('audit.actorType')} value={get('actor')} onChange={(event) => put({ actor: event.target.value })} className="md:w-44">
          <option value="">{t('audit.anyActor')}</option>
          {ACTORS.map((actor) => (
            <option key={actor} value={actor}>
              {t(`audit.actors.${actor}`)}
            </option>
          ))}
        </Select>
        <Select aria-label={t('audit.outcome')} value={get('outcome')} onChange={(event) => put({ outcome: event.target.value })} className="md:w-44">
          <option value="">{t('audit.anyOutcome')}</option>
          {Object.keys(OUTCOMES).map((outcome) => (
            <option key={outcome} value={outcome}>
              {t(`audit.outcomes.${outcome}` as 'audit.title')}
            </option>
          ))}
        </Select>
        {filtered && (
          <Button variant="quiet" onClick={() => setSearch({}, { replace: true, preventScrollReset: true })}>
            {t('common.clearFilters')}
          </Button>
        )}
      </div>
      {filter.target_id && (
        <p className="mb-3 text-ink-2">
          {t('audit.onlyTarget')} <Mono>{items[0]?.target_name ?? filter.target_id}</Mono>
        </p>
      )}
      {canExport && <p className="mb-3 text-sm text-ink-3">{t('audit.exportHint')}</p>}
      {audit.data === undefined ? (
        audit.error ? (
          <ErrorState error={audit.error} onRetry={() => void audit.refetch()} />
        ) : (
          <ListSkeleton rows={8} />
        )
      ) : items.length === 0 ? (
        <EmptyState title={t(filtered ? 'common.noMatches' : 'audit.empty')}>
          {t(filtered ? 'server.noMatchesHint' : 'audit.emptyHint')}
        </EmptyState>
      ) : (
        <>
          <DataTable
            label={t('nav.audit')}
            rows={items}
            rowKey={(row) => String(row.seq)}
            columns={[
              {
                id: 'action',
                header: t('audit.action'),
                phone: 'title',
                cell: (row) => (
                  <button
                    type="button"
                    onClick={() => put({ entry: String(row.seq) })}
                    className="text-left font-medium [overflow-wrap:anywhere] after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent"
                  >
                    {actionName(row.action)}
                  </button>
                ),
              },
              { id: 'actor', header: t('audit.actor'), short: true, cell: (row) => row.actor_name },
              { id: 'target', header: t('audit.target'), short: true, cell: (row) => row.target_name ?? '—' },
              { id: 'outcome', header: t('audit.outcome'), phone: 'corner', cell: (row) => <Outcome outcome={row.outcome} /> },
              { id: 'ip', header: t('audit.ip'), show: 'wide', cell: (row) => (row.ip ? <Mono>{row.ip}</Mono> : '—') },
              { id: 'time', header: t('approval.when'), align: 'right', short: true, cell: (row) => <Time value={row.ts} /> },
            ]}
          />
          {audit.hasNextPage && (
            <Button className="mt-3" busy={audit.isFetchingNextPage} onClick={() => void audit.fetchNextPage()}>
              {t('audit.older')}
            </Button>
          )}
        </>
      )}
      {fetched.error && seq > 0 && !listed && <ErrorState error={fetched.error} />}
      {last && (
        <Details
          entry={open ?? last}
          open={open !== undefined}
          onClose={() => put({ entry: '' })}
          onTarget={(target) => put({ target, entry: '', q: '', actor: '', outcome: '' })}
        />
      )}
    </>
  )
}

function Details({
  entry,
  open,
  onClose,
  onTarget,
}: {
  entry: AuditEntry
  open: boolean
  onClose: () => void
  onTarget: (target: string) => void
}) {
  const { t, i18n } = useTranslation()
  const actionName = useActionName()
  return (
    <SidePanel open={open} onOpenChange={onClose} title={actionName(entry.action)} description={<Outcome outcome={entry.outcome} />}>
      <div className="space-y-5">
        <KeyValueList
          items={[
            [t('approval.when'), absoluteTime(entry.ts, i18n.language)],
            [t('audit.actor'), `${entry.actor_name} (${t(`audit.actors.${entry.actor_type}`)})`],
            [t('audit.code'), <Mono key="code">{entry.action}</Mono>],
            [t('audit.target'), entry.target_name],
            [t('audit.targetType'), entry.target_type],
            [t('audit.ip'), entry.ip && <Mono>{entry.ip}</Mono>],
            [t('audit.record'), String(entry.seq)],
          ]}
        />
        {Object.keys(entry.detail).length > 0 && (
          <CodeBlock code={JSON.stringify(entry.detail, null, 2)} label={t('audit.detail')} wrap />
        )}
        {entry.target_id && (
          <Button onClick={() => onTarget(entry.target_id ?? '')}>{t('audit.showTarget')}</Button>
        )}
      </div>
    </SidePanel>
  )
}
