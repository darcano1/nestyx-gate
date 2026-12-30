import { useQuery } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { download } from '@/api/client'
import { queries } from '@/api/queries'
import { useAction } from '@/lib/use-action'
import { Button } from './ui/button'
import { CodeBlock } from './ui/data'
import { Notice } from './ui/notice'
import { QueryView } from './ui/state'
import { Tabs } from './ui/tabs'

/** A new token, shown once, in the forms a shell accepts it. It stays in memory only. */
export function TokenReveal({ token, agentName }: { token: string; agentName: string }) {
  const { t } = useTranslation()
  const variable = t('onboarding.client.variable')
  return (
    <>
      <Notice tone="warn" className="mb-3">
        {t('onboarding.client.once', { agent: agentName })}
      </Notice>
      <Tabs
        label={t('onboarding.client.shell')}
        tabs={[
          {
            id: 'posix',
            label: 'Linux, macOS',
            content: <CodeBlock code={`export NESTYX_GATE_TOKEN='${token}'`} label={variable} wrap />,
          },
          {
            id: 'powershell',
            label: 'PowerShell',
            content: <CodeBlock code={`$env:NESTYX_GATE_TOKEN = '${token}'`} label={variable} wrap />,
          },
          {
            id: 'plain',
            label: t('onboarding.client.plain'),
            content: <CodeBlock code={token} label={t('onboarding.client.token')} wrap />,
          },
        ]}
      />
    </>
  )
}

export function CertificateDownload() {
  const { t } = useTranslation()
  const certificate = useAction({ action: () => download('/api/ca.crt', 'nestyx-gate-ca.crt') })
  return (
    <div>
      <h3 className="mb-1 text-md">{t('onboarding.client.certificate')}</h3>
      <p className="mb-3 max-w-prose text-ink-2">{t('onboarding.client.certificateHint')}</p>
      <Button
        busy={certificate.pending}
        onClick={() => certificate.start(undefined)}
        icon={<Download className="size-4" aria-hidden />}
      >
        {t('onboarding.client.download')}
      </Button>
    </div>
  )
}

export function ClientConfigs() {
  const { t } = useTranslation()
  const configs = useQuery(queries.clientConfigs())
  return (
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
  )
}

/** What a client needs besides its token. */
export function ClientSetup() {
  return (
    <>
      <CertificateDownload />
      <ClientConfigs />
    </>
  )
}
