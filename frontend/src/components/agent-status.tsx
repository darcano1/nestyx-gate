import { useTranslation } from 'react-i18next'
import type { Agent, AgentToken } from '@/api/types'
import { useNow } from '@/lib/use-now'
import { Status } from './ui/status'

export const tokenState = (token: AgentToken, now: number) =>
  token.revoked_at !== null ? 'revoked' : token.expires_at <= now ? 'expired' : 'active'

export const activeTokens = (agent: Agent, now: number) =>
  agent.tokens.filter((token) => tokenState(token, now) === 'active')

/** Whether the agent can work at all, and whether it does. */
export function AgentStatus({ agent }: { agent: Agent }) {
  const { t } = useTranslation()
  const now = useNow()
  if (agent.disabled) return <Status tone="idle">{t('agent.state.disabled')}</Status>
  if (agent.running > 0) return <Status tone="progress">{t('agent.state.working')}</Status>
  if (!activeTokens(agent, now).length) return <Status tone="warn">{t('agent.state.noToken')}</Status>
  return <Status tone="ok">{t('agent.state.enabled')}</Status>
}
