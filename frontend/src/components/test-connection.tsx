import { PlugZap } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import type { Server, TestResult } from '@/api/types'
import { useAction } from '@/lib/use-action'
import { TestStatus } from './states'
import { Button } from './ui/button'
import { Notice } from './ui/notice'
import { Time } from './ui/data'

/** Opens a real SSH connection through the server's VPN. A failed test is a result, not an error. */
export function useServerTest(server: Pick<Server, 'id'>) {
  return useAction({
    action: () => api.post('/api/servers/{server_id}/test', { path: { server_id: server.id } }),
    refresh: ['servers', 'overview', 'vpns'],
  })
}

export function TestButton({ test, primary }: { test: ReturnType<typeof useServerTest>; primary?: boolean }) {
  const { t } = useTranslation()
  return (
    <Button
      variant={primary ? 'primary' : 'secondary'}
      busy={test.pending}
      onClick={() => test.start(undefined)}
      icon={<PlugZap className="size-4" aria-hidden />}
    >
      {t(test.pending ? 'server.test.running' : 'server.test.action')}
    </Button>
  )
}

export function TestSummary({ test }: { test: TestResult | null }) {
  const { t } = useTranslation()
  return (
    <div role="status" className="space-y-2">
      {test?.ok === false ? (
        <Notice tone="danger" title={t('server.test.failedTitle')}>
          {test.message} <Time value={test.at} />
        </Notice>
      ) : (
        <p className="flex flex-wrap items-center gap-x-2">
          <TestStatus test={test} />
          {test && (
            <span className="text-ink-2">
              {test.latency_ms !== null && test.latency_ms !== undefined && t('server.test.latency', { ms: test.latency_ms })}{' '}
              <Time value={test.at} />
            </span>
          )}
        </p>
      )}
    </div>
  )
}
