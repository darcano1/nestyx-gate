import { useQuery } from '@tanstack/react-query'
import { OctagonX, Pencil, Power, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Agent } from '@/api/types'
import { Can, useCan } from '@/app/session'
import { AccessSection } from '@/components/agent-access'
import { AgentFormDialog } from '@/components/agent-form'
import { AgentStatus } from '@/components/agent-status'
import { TokenSection } from '@/components/agent-tokens'
import { ExecutionTable } from '@/components/executions'
import { Button } from '@/components/ui/button'
import { KeyValueList, Mono, Time } from '@/components/ui/data'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Notice } from '@/components/ui/notice'
import { PageHeader, Section, Split } from '@/components/ui/page'
import { QueryView } from '@/components/ui/state'
import { useAction } from '@/lib/use-action'

export default function AgentDetail() {
  const { id = '' } = useParams()
  const [deleting, setDeleting] = useState(false)
  // Paused while deleting: the live event arrives before this page is gone.
  const agent = useQuery({ ...queries.agent(id), enabled: !deleting })
  return <QueryView query={agent}>{(data) => <Detail agent={data} onDeleting={setDeleting} />}</QueryView>
}

function Detail({ agent, onDeleting }: { agent: Agent; onDeleting: (value: boolean) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const canStop = useCan('operator')
  const [dialog, setDialog] = useState<'edit' | 'stop' | 'disable' | 'delete' | null>(null)
  const close = () => setDialog(null)
  const path = { agent_id: agent.id }
  const stop = useAction({
    action: () => api.post('/api/agents/{agent_id}/stop', { path }),
    success: t('agent.stopped', { name: agent.name }),
    refresh: ['agents', 'executions', 'overview', 'audit'],
  })
  const toggle = useAction({
    action: (disabled: boolean) => api.patch('/api/agents/{agent_id}', { path, body: { disabled } }),
    success: (_, disabled) => t(disabled ? 'agent.disabledToast' : 'agent.enabledToast', { name: agent.name }),
    refresh: ['agents', 'executions', 'overview'],
  })
  const remove = useAction({
    action: async () => {
      onDeleting(true)
      try {
        return await api.delete('/api/agents/{agent_id}', { path })
      } catch (error) {
        onDeleting(false)
        throw error
      }
    },
    success: t('agent.deleted', { name: agent.name }),
    refresh: ['agents', 'grants', 'executions', 'overview'],
    onDone: () => navigate('/agents'),
  })
  return (
    <>
      <PageHeader
        title={agent.name}
        description={agent.description}
        meta={<AgentStatus agent={agent} />}
        back={{ to: '/agents', label: t('nav.agents') }}
        actions={
          <>
            {canStop && (
              <Button variant="danger-outline" onClick={() => setDialog('stop')} icon={<OctagonX className="size-4" aria-hidden />}>
                {t('agent.stop')}
              </Button>
            )}
            <Can role="admin">
              <Button onClick={() => setDialog('edit')} icon={<Pencil className="size-4" aria-hidden />}>
                {t('common.edit')}
              </Button>
              <Button
                busy={toggle.pending}
                onClick={() => (agent.disabled ? toggle.start(false) : setDialog('disable'))}
                icon={<Power className="size-4" aria-hidden />}
              >
                {t(agent.disabled ? 'agent.enable' : 'agent.disable')}
              </Button>
              <Button variant="danger-outline" onClick={() => setDialog('delete')} icon={<Trash2 className="size-4" aria-hidden />}>
                {t('common.delete')}
              </Button>
            </Can>
          </>
        }
      />
      {agent.disabled && (
        <Notice tone="warn" className="mb-6">
          {t('agent.disabledNotice')}
        </Notice>
      )}
      <Split
        main={
          <>
            <TokenSection agent={agent} />
            <AccessSection agent={agent} />
            <Activity agent={agent} />
          </>
        }
        aside={
          <Section title={t('server.details')}>
            <KeyValueList
              className="border-t border-line pt-3"
              items={[
                [
                  t('agent.networks'),
                  agent.allowed_networks.length ? (
                    <Mono>{agent.allowed_networks.join(', ')}</Mono>
                  ) : (
                    t('agent.anyNetwork')
                  ),
                ],
                [t('agent.lastUsed'), agent.last_seen_at ? <Time value={agent.last_seen_at} /> : t('server.never')],
                [t('agent.running'), String(agent.running)],
                [t('credential.created'), <Time key="created" value={agent.created_at} />],
              ]}
            />
          </Section>
        }
      />
      <AgentFormDialog open={dialog === 'edit'} agent={agent} onClose={close} onSaved={close} />
      <ConfirmDialog
        open={dialog === 'stop'}
        onOpenChange={close}
        title={t('agent.stopTitle', { name: agent.name })}
        description={t('agent.stopHint')}
        action={t('agent.stop')}
        onConfirm={() => stop.run(undefined)}
      />
      <ConfirmDialog
        open={dialog === 'disable'}
        onOpenChange={close}
        title={t('agent.disableTitle', { name: agent.name })}
        description={t('agent.disableHint')}
        action={t('agent.disable')}
        onConfirm={() => toggle.run(true)}
      />
      <ConfirmDialog
        open={dialog === 'delete'}
        onOpenChange={close}
        title={t('agent.deleteTitle', { name: agent.name })}
        description={t('agent.deleteHint')}
        action={t('agent.delete')}
        typed={agent.name}
        onConfirm={() => remove.run(undefined)}
      />
    </>
  )
}

function Activity({ agent }: { agent: Agent }) {
  const { t } = useTranslation()
  const executions = useQuery(queries.executions({ agent_id: agent.id, limit: 10 }))
  return (
    <Section
      title={t('overview.recent')}
      actions={
        <Link className="link" to={`/jobs?agent=${agent.id}`}>
          {t('agent.allJobs')}
        </Link>
      }
    >
      <QueryView query={executions}>
        {({ items }) =>
          items.length ? (
            <ExecutionTable label={t('overview.recent')} executions={items} />
          ) : (
            <p className="border-y border-line px-2 py-4 text-ink-2">{t('agent.noActivity')}</p>
          )
        }
      </QueryView>
    </Section>
  )
}
