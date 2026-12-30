import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Download } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { api, ApiError, download } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Overview, PolicyInput, Server } from '@/api/types'
import { useCan } from '@/app/session'
import { ServerForm } from '@/components/server-form'
import { TestButton, TestSummary, useServerTest } from '@/components/test-connection'
import { Button } from '@/components/ui/button'
import { CodeBlock, Time } from '@/components/ui/data'
import { Field, FormError } from '@/components/ui/field'
import { Checkbox, Input, Select, Textarea } from '@/components/ui/input'
import { Notice } from '@/components/ui/notice'
import { PageHeader } from '@/components/ui/page'
import { QueryView } from '@/components/ui/state'
import { Status, StatusGlyph } from '@/components/ui/status'
import { Tabs } from '@/components/ui/tabs'
import { toast } from '@/components/ui/toast'
import { VpnImport } from '@/components/vpn-import'
import { cn } from '@/lib/cn'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { lines, validators } from '@/lib/validate'

const STEPS = ['vpn', 'server', 'test', 'access', 'client', 'check'] as const
type Step = (typeof STEPS)[number]

interface Issued {
  token: string
  agentId: string
  agentName: string
}

/**
 * The way from an empty gateway to an agent that works. Progress comes from what exists on the
 * gateway, so it can be left and continued at any time; only the token lives in memory.
 */
export default function OnboardingPage() {
  const { t } = useTranslation()
  const overview = useQuery(queries.overview())
  const canSetUp = useCan('admin')
  return (
    <>
      <PageHeader title={t('onboarding.title')} description={t('onboarding.description')} />
      {canSetUp ? (
        <QueryView query={overview}>{(data) => <Wizard overview={data} />}</QueryView>
      ) : (
        <Notice tone="warn">{t('common.adminOnly')}</Notice>
      )}
    </>
  )
}

function Wizard({ overview }: { overview: Overview }) {
  const { t } = useTranslation()
  const [search, setSearch] = useSearchParams()
  const [issued, setIssued] = useState<Issued>()
  const heading = useRef<HTMLHeadingElement>(null)
  const strip = useRef<HTMLOListElement>(null)
  const { checklist } = overview
  const done: Record<Step, boolean> = {
    vpn: checklist.vpn,
    server: checklist.server,
    test: checklist.tested,
    access: checklist.agent && checklist.grant,
    client: checklist.first_call,
    check: checklist.first_call,
  }
  // The VPN is optional: once a server exists the question is settled.
  // Fixed on arrival: saving refreshes the checklist, and that must not move the page by itself.
  const [first] = useState(() => STEPS.find((step) => !done[step] && !(step === 'vpn' && done.server)) ?? 'check')
  const current = STEPS.find((step) => step === search.get('step')) ?? first
  // On small screens the steps scroll sideways: keep the current one in sight.
  useEffect(() => {
    const item = strip.current?.querySelector<HTMLElement>('[aria-current]')
    if (item) strip.current?.scrollTo({ left: item.offsetLeft - 16 })
  }, [current])
  const go = (step: Step, extra: Record<string, string> = {}) => {
    const kept = search.get('server')
    setSearch({ ...(kept ? { server: kept } : {}), ...extra, step })
    requestAnimationFrame(() => heading.current?.focus())
  }
  const next = (extra?: Record<string, string>) => go(STEPS[STEPS.indexOf(current) + 1] ?? 'check', extra)

  const content: Record<Step, () => ReactNode> = {
    vpn: () => (
      <VpnImport
        onSaved={(vpn) => {
          toast.success(t('vpn.import.done', { name: vpn.name }))
          next({ vpn: vpn.id })
        }}
        secondary={
          <Button variant="quiet" onClick={() => next()}>
            {t('onboarding.vpn.skip')}
          </Button>
        }
      />
    ),
    server: () => (
      <ServerForm
        brief
        defaultVpn={search.get('vpn') ?? undefined}
        onSaved={(server) => {
          toast.success(t('server.added', { name: server.alias }))
          next({ server: server.id })
        }}
        secondary={
          done.server && (
            <Button variant="quiet" onClick={() => next()}>
              {t('onboarding.server.useExisting')}
            </Button>
          )
        }
      />
    ),
    test: () => <TestStep wanted={search.get('server')} onNext={(server) => next({ server })} />,
    access: () => (
      <AccessStep
        wanted={search.get('server')}
        onDone={(result) => {
          setIssued(result)
          next()
        }}
        onSkip={done.access ? () => next() : undefined}
      />
    ),
    client: () => <ClientStep issued={issued} onNext={() => next()} onNewToken={() => go('access')} />,
    check: () => <CheckStep agentId={issued?.agentId} />,
  }

  return (
    <div className="grid grid-cols-1 gap-x-12 gap-y-6 lg:grid-cols-[14rem_minmax(0,1fr)]">
      <nav aria-label={t('onboarding.steps')}>
        <ol ref={strip} className="relative flex gap-1 overflow-x-auto pb-1 max-lg:-mx-1 max-lg:px-1 lg:sticky lg:top-20 lg:flex-col">
          {STEPS.map((step, index) => (
            <li key={step} className="shrink-0">
              <button
                type="button"
                onClick={() => go(step)}
                aria-current={step === current ? 'step' : undefined}
                className={cn(
                  'control-height flex w-full items-center gap-2.5 rounded-md px-2 text-left',
                  step === current ? 'bg-accent-soft font-medium' : 'text-ink-2 hover:bg-hover hover:text-ink',
                )}
              >
                <StatusGlyph tone={done[step] ? 'ok' : 'idle'} />
                <span>
                  {index + 1}. {t(`onboarding.${step}.title`)}
                </span>
                <span className="sr-only">({t(done[step] ? 'common.done' : 'common.open')})</span>
              </button>
            </li>
          ))}
        </ol>
      </nav>
      <section aria-labelledby="step-title" className="min-w-0">
        <h2 id="step-title" ref={heading} tabIndex={-1} className="text-lg outline-none">
          {t(`onboarding.${current}.heading`)}
        </h2>
        <p className="mt-1 mb-6 max-w-prose text-ink-2">{t(`onboarding.${current}.description`)}</p>
        {content[current]()}
      </section>
    </div>
  )
}

/** The server the wizard is about: the one just added, else the newest. */
function pickServer(servers: Server[], wanted: string | null): Server | undefined {
  return servers.find((server) => server.id === wanted) ?? [...servers].sort((a, b) => b.created_at - a.created_at)[0]
}

function NextButton({ onClick, children, primary = true }: { onClick: () => void; children: ReactNode; primary?: boolean }) {
  return (
    <Button variant={primary ? 'primary' : 'secondary'} onClick={onClick}>
      {children}
      <ArrowRight className="size-4" aria-hidden />
    </Button>
  )
}

function TestStep({ wanted, onNext }: { wanted: string | null; onNext: (server: string) => void }) {
  const { t } = useTranslation()
  const servers = useQuery(queries.servers())
  const [chosen, setChosen] = useState(wanted)
  return (
    <QueryView query={servers}>
      {(data) => {
        const server = pickServer(data, chosen)
        if (!server) return <Notice tone="warn">{t('onboarding.needServer')}</Notice>
        return (
          <div className="max-w-2xl space-y-5">
            {data.length > 1 && (
              <Field label={t('server.one')} className="max-w-sm">
                {(props) => (
                  <Select {...props} value={server.id} onChange={(event) => setChosen(event.target.value)}>
                    {data.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.alias}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            )}
            <TestPanel key={server.id} server={server} onNext={() => onNext(server.id)} />
          </div>
        )
      }}
    </QueryView>
  )
}

function TestPanel({ server, onNext }: { server: Server; onNext: () => void }) {
  const { t } = useTranslation()
  const test = useServerTest(server)
  const ok = server.last_test?.ok ?? false
  return (
    <>
      <p>
        <span className="font-medium">{server.alias}</span>{' '}
        <span className="font-mono text-sm text-ink-2">
          {server.username}@{server.host}:{server.port}
        </span>{' '}
        <span className="text-ink-2">
          {server.vpn ? t('onboarding.test.through', { name: server.vpn.name }) : t('server.direct')}
        </span>
      </p>
      <TestSummary test={server.last_test} />
      {server.last_test?.ok === false && server.credential && (
        <p className="text-ink-2">
          {t('onboarding.test.keyHint', { user: server.username })}{' '}
          <Link className="link" to={`/servers/${server.id}/edit`}>
            {t('onboarding.test.editServer')}
          </Link>
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <TestButton test={test} primary={!ok} />
        <NextButton primary={ok} onClick={onNext}>
          {t(ok ? 'common.continue' : 'onboarding.test.later')}
        </NextButton>
      </div>
    </>
  )
}

const NEW_AGENT = 'new'
const NEW_POLICY = { read_only: 'new:read_only', restricted: 'new:restricted' }

function AccessStep({
  wanted,
  onDone,
  onSkip,
}: {
  wanted: string | null
  onDone: (result: Issued) => void
  onSkip?: () => void
}) {
  const servers = useQuery(queries.servers())
  const { t } = useTranslation()
  return (
    <QueryView query={servers}>
      {(data) => {
        const server = pickServer(data, wanted)
        if (!server) return <Notice tone="warn">{t('onboarding.needServer')}</Notice>
        return <AccessForm servers={data} server={server} onDone={onDone} onSkip={onSkip} />
      }}
    </QueryView>
  )
}

function AccessForm({
  servers,
  server,
  onDone,
  onSkip,
}: {
  servers: Server[]
  server: Server
  onDone: (result: Issued) => void
  onSkip?: () => void
}) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const agents = useQuery(queries.agents())
  const policies = useQuery(queries.policies())
  // Four requests make one step. What succeeded is remembered, so trying again does not repeat it.
  const created = useRef<{ agent?: string; policy?: string; granted?: string }>({})
  const form = useForm({
    initial: {
      agent: NEW_AGENT,
      name: '',
      server_id: server.id,
      policy: NEW_POLICY.read_only,
      policy_name: t('onboarding.access.defaultPolicy'),
      paths: server.directories.map((entry) => entry.path).join('\n'),
      commands: '',
      approve: true,
      token_label: t('onboarding.access.defaultToken'),
      days: '90',
    },
    validate: (values) => {
      const isNew = values.policy.startsWith('new:')
      return {
        name: values.agent === NEW_AGENT ? check.required(values.name) : undefined,
        policy_name: isNew ? check.required(values.policy_name) : undefined,
        paths: isNew ? lines(values.paths).map(check.path).find(Boolean) : undefined,
        commands: values.policy === NEW_POLICY.restricted && !lines(values.commands).length ? t('onboarding.access.needCommand') : undefined,
        token_label: check.required(values.token_label),
        days: check.number(values.days, 1, 365),
      }
    },
    onSubmit: async (values) => {
      const memory = created.current
      try {
        let agent_id = values.agent
        if (agent_id === NEW_AGENT) {
          memory.agent ??= (
            await api.post('/api/agents', { body: { name: values.name, description: '', allowed_networks: [] } })
          ).id
          agent_id = memory.agent
        }
        let policy_id = values.policy
        if (values.policy.startsWith('new:')) {
          const mode = values.policy === NEW_POLICY.restricted ? 'restricted' : 'read_only'
          const body: PolicyInput = {
            name: values.policy_name,
            description: '',
            mode,
            rules: {
              allowed_paths: lines(values.paths),
              allowed_commands: mode === 'restricted' ? lines(values.commands) : [],
              allow_upload: false,
              require_approval: mode === 'restricted' && values.approve ? ['command'] : [],
              max_command_seconds: 600,
              max_job_seconds: 14_400,
            },
          }
          const saved = await (
            memory.policy
              ? api.put('/api/policies/{policy_id}', { path: { policy_id: memory.policy }, body })
              : api.post('/api/policies', { body })
          ).catch((error: unknown) => {
            // Both the agent and the policy have a name; say which one is taken.
            if (!(error instanceof ApiError) || error.code !== 'name_taken') throw error
            throw new ApiError('invalid_request', error.message, 422, [{ field: 'policy_name', message: error.message }])
          })
          memory.policy = saved.id
          policy_id = memory.policy
        }
        const grant = `${agent_id}|${policy_id}|${values.server_id}`
        if (memory.granted !== grant) {
          await api.post('/api/grants', { body: { agent_id, policy_id, server_id: values.server_id } })
          memory.granted = grant
        }
        const token = await api.post('/api/agents/{agent_id}/tokens', {
          path: { agent_id },
          body: { label: values.token_label, expires_in_days: Number(values.days) },
        })
        const agentName = agents.data?.find((agent) => agent.id === agent_id)?.name ?? values.name
        onDone({ token: token.token, agentId: agent_id, agentName })
      } finally {
        await invalidate(client, 'agents', 'policies', 'grants', 'overview')
      }
    },
    codeFields: { name_taken: 'name' },
  })
  const { values } = form
  const isNew = values.policy.startsWith('new:')
  return (
    <form {...form.formProps} className="max-w-2xl space-y-5">
      <div className="grid gap-4 sm:grid-cols-2">
        {agents.data && agents.data.length > 0 && (
          <Field label={t('execution.agent')}>
            {(props) => (
              <Select {...props} {...form.input('agent')}>
                <option value={NEW_AGENT}>{t('onboarding.access.newAgent')}</option>
                {agents.data.map((agent) => (
                  <option key={agent.id} value={agent.id}>
                    {agent.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )}
        {values.agent === NEW_AGENT && (
          <Field label={t('onboarding.access.agentName')} hint={t('onboarding.access.agentHint')} error={form.error('name')} required>
            {(props) => <Input {...props} {...form.input('name')} maxLength={80} />}
          </Field>
        )}
        <Field label={t('onboarding.access.server')}>
          {(props) => (
            <Select {...props} {...form.input('server_id')}>
              {servers.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.alias}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>
      <Field label={t('onboarding.access.policy')} hint={isNew ? t(`onboarding.access.hint.${values.policy === NEW_POLICY.restricted ? 'restricted' : 'read_only'}`) : undefined}>
        {(props) => (
          <Select {...props} {...form.input('policy')}>
            <option value={NEW_POLICY.read_only}>{t('onboarding.access.newReadOnly')}</option>
            <option value={NEW_POLICY.restricted}>{t('onboarding.access.newRestricted')}</option>
            {policies.data?.map((policy) => (
              <option key={policy.id} value={policy.id}>
                {policy.name} ({t(`mode.${policy.mode}`)})
              </option>
            ))}
          </Select>
        )}
      </Field>
      {isNew && (
        <>
          <Field label={t('onboarding.access.policyName')} error={form.error('policy_name')} required className="max-w-sm">
            {(props) => <Input {...props} {...form.input('policy_name')} maxLength={80} />}
          </Field>
          <Field label={t('onboarding.access.paths')} hint={t('onboarding.access.pathsHint')} error={form.error('paths')} optional>
            {(props) => <Textarea {...props} {...form.input('paths')} mono rows={3} placeholder="/var/log" />}
          </Field>
        </>
      )}
      {values.policy === NEW_POLICY.restricted && (
        <>
          <Field label={t('onboarding.access.commands')} hint={t('onboarding.access.commandsHint')} error={form.error('commands')} required>
            {(props) => (
              <Textarea {...props} {...form.input('commands')} mono rows={4} placeholder={'systemctl status {word}\njournalctl -u {word} -n {int}'} />
            )}
          </Field>
          <Checkbox
            label={t('onboarding.access.approve')}
            hint={t('onboarding.access.approveHint')}
            checked={values.approve}
            onCheckedChange={(checked) => form.set('approve', checked)}
          />
        </>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('onboarding.access.tokenLabel')} error={form.error('token_label')} required>
          {(props) => <Input {...props} {...form.input('token_label')} maxLength={80} />}
        </Field>
        <Field label={t('onboarding.access.days')} error={form.error('days')} required>
          {(props) => <Input {...props} {...form.input('days')} inputMode="numeric" />}
        </Field>
      </div>
      <FormError message={form.formError} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" busy={form.pending}>
          {t('onboarding.access.action')}
        </Button>
        {onSkip && (
          <Button variant="quiet" onClick={onSkip}>
            {t('onboarding.access.keepExisting')}
          </Button>
        )}
      </div>
    </form>
  )
}

function ClientStep({ issued, onNext, onNewToken }: { issued?: Issued; onNext: () => void; onNewToken: () => void }) {
  const { t } = useTranslation()
  const configs = useQuery(queries.clientConfigs())
  const certificate = useAction({ action: () => download('/api/ca.crt', 'nestyx-gate-ca.crt') })
  return (
    <div className="max-w-3xl space-y-8">
      <div>
        <h3 className="mb-2 text-md">{t('onboarding.client.token')}</h3>
        {issued ? (
          <>
            <Notice tone="warn" className="mb-3">
              {t('onboarding.client.once', { agent: issued.agentName })}
            </Notice>
            <Tabs
              label={t('onboarding.client.shell')}
              tabs={[
                {
                  id: 'posix',
                  label: 'Linux, macOS',
                  content: <CodeBlock code={`export NESTYX_GATE_TOKEN='${issued.token}'`} label={t('onboarding.client.variable')} wrap />,
                },
                {
                  id: 'powershell',
                  label: 'PowerShell',
                  content: <CodeBlock code={`$env:NESTYX_GATE_TOKEN = '${issued.token}'`} label={t('onboarding.client.variable')} wrap />,
                },
                { id: 'plain', label: t('onboarding.client.plain'), content: <CodeBlock code={issued.token} label={t('onboarding.client.token')} wrap /> },
              ]}
            />
          </>
        ) : (
          <Notice action={<Button onClick={onNewToken}>{t('onboarding.client.newToken')}</Button>}>{t('onboarding.client.gone')}</Notice>
        )}
      </div>
      <div>
        <h3 className="mb-1 text-md">{t('onboarding.client.certificate')}</h3>
        <p className="mb-3 max-w-prose text-ink-2">{t('onboarding.client.certificateHint')}</p>
        <Button busy={certificate.pending} onClick={() => certificate.start(undefined)} icon={<Download className="size-4" aria-hidden />}>
          {t('onboarding.client.download')}
        </Button>
      </div>
      <div>
        <h3 className="mb-1 text-md">{t('onboarding.client.configure')}</h3>
        <QueryView query={configs}>
          {(data) => (
            <Tabs
              label={t('onboarding.client.configure')}
              tabs={data.map((config) => ({
                id: config.client,
                label: config.title,
                content: (
                  <div className="space-y-3">
                    <CodeBlock code={config.content} label={config.file ?? t('onboarding.client.terminal')} />
                    <p className="max-w-prose text-ink-2">{config.note}</p>
                  </div>
                ),
              }))}
            />
          )}
        </QueryView>
      </div>
      <NextButton onClick={onNext}>{t('common.continue')}</NextButton>
    </div>
  )
}

function CheckStep({ agentId }: { agentId?: string }) {
  const { t } = useTranslation()
  // Reading does not always cause an event, so ask as well until the first call has arrived.
  const agents = useQuery({
    ...queries.agents(),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.some((agent) => agent.last_seen_at !== null) ? false : 3000),
  })
  const client = useQueryClient()
  const seen = (agents.data ?? [])
    .filter((agent) => agent.last_seen_at !== null && (!agentId || agent.id === agentId))
    .sort((a, b) => (b.last_seen_at ?? 0) - (a.last_seen_at ?? 0))[0]
  const arrived = seen !== undefined
  // The list of steps reads the overview, which has no event for a first call.
  useEffect(() => {
    if (arrived) void invalidate(client, 'overview')
  }, [arrived, client])
  return (
    <div className="max-w-2xl space-y-6">
      <div role="status" className="border-y border-line px-2 py-4">
        {seen?.last_seen_at ? (
          <p className="flex flex-wrap items-baseline gap-x-2">
            <Status tone="ok" className="font-medium">
              {t('onboarding.check.done', { agent: seen.name })}
            </Status>
            <span className="text-ink-2">
              <Time value={seen.last_seen_at} />
            </span>
          </p>
        ) : (
          <Status tone="progress">{t('onboarding.check.waiting')}</Status>
        )}
      </div>
      {seen ? (
        <Button variant="primary" asChild>
          <Link to="/">{t('onboarding.check.finish')}</Link>
        </Button>
      ) : (
        <>
          <CodeBlock code={t('onboarding.check.prompt')} label={t('onboarding.check.promptLabel')} wrap />
          <div>
            <h3 className="mb-1 font-medium">{t('onboarding.check.trouble')}</h3>
            <ul className="list-disc space-y-1 pl-5 text-ink-2">
              <li>{t('onboarding.check.troubleToken')}</li>
              <li>{t('onboarding.check.troubleCertificate')}</li>
              <li>{t('onboarding.check.troublePort')}</li>
            </ul>
          </div>
          <Button variant="quiet" asChild>
            <Link to="/">{t('onboarding.check.later')}</Link>
          </Button>
        </>
      )}
    </div>
  )
}
