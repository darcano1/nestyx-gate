import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { queries } from '@/api/queries'
import type { Checklist, Overview } from '@/api/types'
import { useCan } from '@/app/session'
import { ExecutionTable } from '@/components/executions'
import { Button } from '@/components/ui/button'
import { KeyValueList, Time } from '@/components/ui/data'
import { PageHeader, Section, Split } from '@/components/ui/page'
import { QueryView } from '@/components/ui/state'
import { StatusGlyph, type Tone } from '@/components/ui/status'
import { useNow } from '@/lib/use-now'

const STEPS = ['server', 'tested', 'agent', 'grant', 'first_call'] as const satisfies (keyof Checklist)[]
const WEEK = 7 * 86_400

export default function OverviewPage() {
  const { t } = useTranslation()
  const overview = useQuery(queries.overview())
  return (
    <>
      <PageHeader title={t('nav.overview')} />
      <QueryView query={overview}>{(data) => <Content data={data} />}</QueryView>
    </>
  )
}

function Content({ data }: { data: Overview }) {
  const { t } = useTranslation()
  const vault = data.vault as { secrets?: number; cipher?: string } | null
  return (
    <Split
      main={
        <>
          <SetupProgress checklist={data.checklist} />
          <Attention data={data} />
          {data.running.length > 0 && (
            <Section title={t('overview.running')}>
              <ExecutionTable label={t('overview.running')} executions={data.running} />
            </Section>
          )}
          <Section title={t('overview.recent')}>
            {data.recent.length ? (
              <ExecutionTable label={t('overview.recent')} executions={data.recent} />
            ) : (
              <p className="border-y border-line px-2 py-4 text-ink-2">{t('overview.noRecent')}</p>
            )}
          </Section>
        </>
      }
      aside={
        <Section title={t('overview.gateway')}>
          <KeyValueList
            className="border-t border-line pt-3"
            items={[
              [t('nav.servers'), String(data.servers)],
              [t('nav.connections'), t('overview.vpnsUp', { up: data.vpns_up, total: data.vpns })],
              [t('nav.agents'), String(data.agents)],
              [t('overview.operations'), String(data.operations_24h)],
              [t('overview.denied'), String(data.denied_24h)],
              [t('overview.fullAccess'), t(data.full_access_enabled ? 'overview.fullAccessOn' : 'overview.fullAccessOff')],
              [
                t('overview.secrets'),
                vault?.secrets !== undefined && t('overview.secretsStored', { count: vault.secrets, cipher: vault.cipher ?? '' }),
              ],
              [t('overview.version'), data.version],
            ]}
          />
        </Section>
      }
    />
  )
}

/** Shown until the first agent has worked through the gateway. */
function SetupProgress({ checklist }: { checklist: Checklist }) {
  const { t } = useTranslation()
  const canSetUp = useCan('admin')
  const done = STEPS.filter((step) => checklist[step]).length
  if (done === STEPS.length) return null
  return (
    <section className="mb-8 rounded-md bg-sunken p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-md">{t('overview.setup.title')}</h2>
          <p className="text-ink-2">{t('overview.setup.progress', { done, total: STEPS.length })}</p>
        </div>
        {canSetUp && (
          <Button variant="primary" asChild>
            <Link to="/onboarding">{t(done ? 'overview.setup.continue' : 'overview.setup.start')}</Link>
          </Button>
        )}
      </div>
      <ol className="mt-3 flex flex-wrap gap-x-6 gap-y-1.5">
        {STEPS.map((step) => (
          <li key={step} className="flex items-center gap-1.5">
            <StatusGlyph tone={checklist[step] ? 'ok' : 'idle'} />
            <span className={checklist[step] ? 'text-ink-2' : undefined}>{t(`overview.setup.${step}`)}</span>
            <span className="sr-only">({t(checklist[step] ? 'common.done' : 'common.open')})</span>
          </li>
        ))}
      </ol>
    </section>
  )
}

interface Issue {
  key: string
  tone: Tone
  text: ReactNode
  detail?: ReactNode
  to: string
  action: string
}

function Attention({ data }: { data: Overview }) {
  const { t } = useTranslation()
  const now = useNow()
  const vpns = useQuery(queries.vpns())
  const servers = useQuery(queries.servers())
  const agents = useQuery({ ...queries.agents(), enabled: data.expiring_tokens > 0 })
  const denied = useQuery({ ...queries.audit({ outcome: 'denied', limit: 1 }), enabled: data.denied_24h > 0 })
  const approvals = useQuery({ ...queries.approvals(), enabled: data.pending_approvals > 0 })

  const issues: Issue[] = []
  if (data.pending_approvals > 0) {
    const waiting = approvals.data?.filter((approval) => approval.state === 'pending')
    issues.push({
      key: 'approvals',
      tone: 'pending',
      text: t('overview.attention.approvals', { count: data.pending_approvals }),
      detail: waiting && [...new Set(waiting.map((item) => `${item.agent.name} (${item.server.name})`))].slice(0, 3).join(', '),
      to: '/approvals',
      action: t('overview.attention.review'),
    })
  }
  for (const vpn of vpns.data ?? []) {
    if (vpn.status.state !== 'failed' && vpn.status.state !== 'degraded') continue
    issues.push({
      key: vpn.id,
      tone: vpn.status.state === 'failed' ? 'danger' : 'warn',
      text: t(`overview.attention.vpn_${vpn.status.state}`, { name: vpn.name }),
      detail: vpn.status.message,
      to: `/connections/${vpn.id}`,
      action: t('overview.attention.open'),
    })
  }
  for (const server of servers.data ?? []) {
    if (!server.last_test || server.last_test.ok) continue
    issues.push({
      key: server.id,
      tone: 'danger',
      text: t('overview.attention.test', { name: server.alias }),
      detail: server.last_test.message,
      to: `/servers/${server.id}`,
      action: t('overview.attention.open'),
    })
  }
  for (const agent of agents.data ?? []) {
    for (const token of agent.tokens) {
      if (token.revoked_at !== null || token.expires_at < now || token.expires_at > now + WEEK) continue
      issues.push({
        key: token.id,
        tone: 'warn',
        text: t('overview.attention.token', { token: token.label, agent: agent.name }),
        detail: (
          <>
            {t('overview.attention.expires')} <Time value={token.expires_at} />
          </>
        ),
        to: '/agents',
        action: t('overview.attention.open'),
      })
    }
  }
  if (data.denied_24h > 0) {
    const latest = denied.data?.items[0]
    issues.push({
      key: 'denied',
      tone: 'warn',
      text: t('overview.attention.denied', { count: data.denied_24h }),
      detail: latest && (
        <>
          {t('overview.attention.latest', { name: latest.actor_name })} <Time value={latest.ts} />
        </>
      ),
      to: '/audit',
      action: t('overview.attention.audit'),
    })
  }

  return (
    <Section title={t('overview.attention.title')}>
      {issues.length === 0 ? (
        <p className="flex items-center gap-2 border-y border-line px-2 py-4">
          <StatusGlyph tone="ok" />
          {t('overview.attention.none')}
        </p>
      ) : (
        <ul className="divide-y divide-line border-y border-line">
          {issues.map((issue) => (
            <li key={issue.key} className="flex items-start gap-3 px-2 py-2.5">
              <StatusGlyph tone={issue.tone} className="mt-1" />
              <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                <p className="font-medium">{issue.text}</p>
                {issue.detail && <p className="text-ink-2">{issue.detail}</p>}
              </div>
              <Link to={issue.to} className="link min-h-6 shrink-0">
                {issue.action}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}
