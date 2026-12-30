import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import type { Execution } from '@/api/types'
import { useCan } from '@/app/session'
import { Button } from './ui/button'
import { CodeBlock } from './ui/data'
import { Notice } from './ui/notice'
import { Status } from './ui/status'

/** The newest part is kept; a long build log must not slow the page down. */
const KEEP = 200_000

interface Output {
  stdout: string
  stderr: string
  partial: string
  cut: boolean
  available: boolean
  loaded: boolean
}
const EMPTY: Output = { stdout: '', stderr: '', partial: '', cut: false, available: true, loaded: false }

/**
 * Follows the output of one operation. What the server printed is untrusted: it is only ever
 * rendered as text. Mount with `key={execution.id}`.
 */
export function ExecutionOutputView({ execution }: { execution: Execution }) {
  const { t } = useTranslation()
  const canRead = useCan('operator')
  return (
    <section aria-label={t('execution.output')}>
      <h3 className="mb-2 text-md">{t('execution.output')}</h3>
      {canRead ? <Follow execution={execution} /> : <p className="text-ink-2">{t('execution.outputRole')}</p>}
    </section>
  )
}

function Follow({ execution }: { execution: Execution }) {
  const { t } = useTranslation()
  const [output, setOutput] = useState(EMPTY)
  const [failure, setFailure] = useState<string>()
  const [attempt, setAttempt] = useState(0)
  const id = execution.id

  useEffect(() => {
    const controller = new AbortController()
    let stdout = 0
    let stderr = 0
    let collected = EMPTY
    const follow = async () => {
      for (;;) {
        const started = Date.now()
        const data = await api.get(
          '/api/executions/{execution_id}/output',
          { path: { execution_id: id }, query: { stdout, stderr, wait: 20 } },
          controller.signal,
        )
        const progressed = data.stdout.next > stdout || data.stderr.next > stderr
        stdout = data.stdout.next
        stderr = data.stderr.next
        const out = collected.stdout + data.stdout.text
        const err = collected.stderr + data.stderr.text
        collected = {
          stdout: out.slice(-KEEP),
          stderr: err.slice(-KEEP),
          partial: data.partial,
          cut: collected.cut || data.stdout.dropped || data.stderr.dropped || out.length > KEEP || err.length > KEEP,
          available: data.available,
          loaded: true,
        }
        setOutput(collected)
        const more = progressed && (stdout < data.stdout.total || stderr < data.stderr.total)
        if (data.state !== 'running' && !more) return
        // The gateway waits for news itself; this only stops a tight loop if it cannot.
        if (!more && Date.now() - started < 1000) await new Promise((resolve) => setTimeout(resolve, 1000))
        if (controller.signal.aborted) return
      }
    }
    follow().catch((error: unknown) => {
      if (!controller.signal.aborted) setFailure(error instanceof Error ? error.message : String(error))
    })
    return () => controller.abort()
  }, [id, attempt])

  const box = useRef<HTMLDivElement>(null)
  const follows = useRef(true)
  useLayoutEffect(() => {
    if (!follows.current) return
    for (const pre of box.current?.querySelectorAll('pre') ?? []) pre.scrollTop = pre.scrollHeight
  }, [output])

  const stdout = output.stdout + output.partial
  const empty = output.loaded && !stdout && !output.stderr
  return (
    <div
      ref={box}
      className="space-y-3"
      onScrollCapture={(event) => {
        const pre = event.target as HTMLElement
        follows.current = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 24
      }}
    >
      {failure && (
        <div role="alert">
          <Notice
            tone="danger"
            action={
              <Button
                onClick={() => {
                  setFailure(undefined)
                  setAttempt(attempt + 1)
                }}
              >
                {t('common.retry')}
              </Button>
            }
          >
            {failure}
          </Notice>
        </div>
      )}
      {!output.loaded && !failure && <Status tone="progress">{t('common.loading')}</Status>}
      {output.cut && <Notice>{t('execution.outputCut')}</Notice>}
      {!output.available && <p className="text-ink-2">{t('execution.outputGone')}</p>}
      {output.available && empty && (
        <p className="text-ink-2">{t(execution.state === 'running' ? 'execution.outputWaiting' : 'execution.outputNone')}</p>
      )}
      {stdout && <CodeBlock code={stdout} label={t('execution.stdout')} wrap />}
      {output.stderr && <CodeBlock code={output.stderr} label={t('execution.stderr')} wrap />}
    </div>
  )
}
