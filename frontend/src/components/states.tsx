import { useTranslation } from 'react-i18next'
import type { Approval, Execution, Mode, TestResult, VpnState } from '@/api/types'
import { Badge, Status, type Tone } from './ui/status'

/** One place that maps the states of the API to shape, colour and words. */

const VPN: Record<VpnState, Tone> = {
  up: 'ok',
  down: 'idle',
  connecting: 'progress',
  degraded: 'warn',
  failed: 'danger',
  unknown: 'unknown',
}
export function VpnStatus({ state }: { state: VpnState }) {
  const { t } = useTranslation()
  return <Status tone={VPN[state]}>{t(`vpn.state.${state}`)}</Status>
}

const EXECUTION: Record<Execution['state'], Tone> = {
  running: 'progress',
  succeeded: 'ok',
  failed: 'danger',
  timed_out: 'danger',
  cancelled: 'idle',
  lost: 'warn',
}
/** A stop was asked and the server has not confirmed it yet: still 'running' for the API. */
export const isStopping = (execution: Execution) => execution.state === 'running' && Boolean(execution.stop_requested)

export function ExecutionStatus({ execution }: { execution: Execution }) {
  const { t } = useTranslation()
  const { state } = execution
  if (isStopping(execution)) return <Status tone="warn">{t('execution.state.stopping')}</Status>
  return <Status tone={EXECUTION[state]}>{t(`execution.state.${state}`)}</Status>
}

const APPROVAL: Record<Approval['state'], Tone> = {
  pending: 'pending',
  approved: 'ok',
  used: 'ok',
  denied: 'danger',
  expired: 'idle',
}
export function ApprovalStatus({ state }: { state: Approval['state'] }) {
  const { t } = useTranslation()
  return <Status tone={APPROVAL[state]}>{t(`approval.state.${state}`)}</Status>
}

export function TestStatus({ test }: { test: TestResult | null }) {
  const { t } = useTranslation()
  if (!test) return <Status tone="idle">{t('server.test.never')}</Status>
  return <Status tone={test.ok ? 'ok' : 'danger'}>{t(test.ok ? 'server.test.ok' : 'server.test.failed')}</Status>
}

/** Full access is the one mode that must stand out. */
export function ModeBadge({ mode }: { mode: Mode }) {
  const { t } = useTranslation()
  return <Badge tone={mode === 'full' ? 'danger' : 'neutral'}>{t(`mode.${mode}`)}</Badge>
}

export const ENVIRONMENTS = ['production', 'staging', 'development', 'other'] as const

/** Known environments are translated; an administrator may use any other word. */
export function useEnvironmentName() {
  const { t } = useTranslation()
  return (value: string) => {
    const known = ENVIRONMENTS.find((name) => name === value)
    return known ? t(`environment.${known}`) : value
  }
}

export function EnvironmentBadge({ value }: { value: string }) {
  const name = useEnvironmentName()
  return <Badge tone={value === 'production' ? 'accent' : 'neutral'}>{name(value)}</Badge>
}
