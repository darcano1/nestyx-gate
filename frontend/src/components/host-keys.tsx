import { ScanLine } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import type { HostKey } from '@/api/types'
import { cn } from '@/lib/cn'
import { useAction } from '@/lib/use-action'
import { Button } from './ui/button'
import { CopyButton, Mono } from './ui/data'
import { Checkbox } from './ui/input'
import { Notice } from './ui/notice'
import { Status } from './ui/status'

export interface Address {
  host: string
  port: number
  vpn_id: string | null
}
const id = ({ host, port, vpn_id }: Address) => `${vpn_id ?? ''}|${host}|${port}`

export function HostKeyList({ keys, stored }: { keys: HostKey[]; stored?: HostKey[] }) {
  const { t } = useTranslation()
  return (
    <ul className="divide-y divide-line border-y border-line">
      {keys.map((key) => {
        const isNew = stored && !stored.some((other) => other.fingerprint === key.fingerprint)
        return (
          <li key={key.fingerprint} className="flex flex-wrap items-center gap-x-4 gap-y-0.5 py-1.5">
            <span className="w-36 text-ink-2">{key.algorithm}</span>
            <span className="flex min-w-0 flex-1 basis-64 items-center">
              <Mono>{key.fingerprint}</Mono>
              <CopyButton compact text={key.fingerprint} label={t('hostKey.copy')} />
            </span>
            {isNew && <Status tone="warn">{t('hostKey.new')}</Status>}
          </li>
        )
      })}
    </ul>
  )
}

/**
 * Reads the host keys through the gateway and asks the person to compare them. The keys only count
 * for the address they were read from: another host, port or VPN needs another look.
 */
export function HostKeyField({
  address,
  stored,
  storedFor,
  value,
  onChange,
  error,
}: {
  address: Address
  /** Keys saved earlier, with the address they belong to. */
  stored?: HostKey[]
  storedFor?: Address
  value: HostKey[]
  onChange: (keys: HostKey[]) => void
  error?: string
}) {
  const { t } = useTranslation()
  const [scan, setScan] = useState<{ for: string; keys: HostKey[] }>()
  const [failure, setFailure] = useState<string>()
  const here = id(address)
  const known = stored && storedFor && id(storedFor) === here ? stored : undefined
  const found = scan?.for === here ? scan.keys : undefined
  const same = found && known && found.every((key) => known.some((other) => other.fingerprint === key.fingerprint))

  const read = useAction({
    // The address is taken when the scan starts: it may be edited while the answer is on its way.
    action: async (target: Address) => {
      try {
        const { host_keys } = await api.post('/api/servers/scan', { body: target })
        return { for: id(target), keys: host_keys }
      } catch (reason) {
        setFailure(reason instanceof Error ? reason.message : String(reason))
        return null
      }
    },
    onDone: (result) => {
      if (!result) return
      setScan(result)
      if (result.for !== here) return
      const unchanged = known && result.keys.every((key) => known.some((k) => k.fingerprint === key.fingerprint))
      onChange(unchanged ? known : [])
    },
  })

  return (
    <div className="space-y-3">
      {known && !found && <HostKeyList keys={known} />}
      <Button
        busy={read.pending}
        disabled={!address.host.trim() || !Number.isInteger(address.port)}
        icon={<ScanLine className="size-4" aria-hidden />}
        onClick={() => {
          setFailure(undefined)
          read.start(address)
        }}
      >
        {t(known || found ? 'hostKey.scanAgain' : 'hostKey.scan')}
      </Button>
      <div role="status" className="space-y-3">
        {read.pending && <p className="text-ink-2">{t('hostKey.scanning')}</p>}
        {failure && !read.pending && <Notice tone="danger" title={t('hostKey.scanFailed')}>{failure}</Notice>}
        {found && same && <Status tone="ok">{t('hostKey.same')}</Status>}
        {found && !same && (
          <>
            {known && <Notice tone="danger" title={t('hostKey.changed')}>{t('hostKey.changedHint')}</Notice>}
            <HostKeyList keys={found} stored={known} />
            <div className="text-ink-2">
              <p>{t('hostKey.compare')}</p>
              <p className="mt-1">
                <Mono copy>ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</Mono>
              </p>
            </div>
            <div className={cn(error && 'rounded-md outline-2 outline-offset-4 outline-danger')}>
              <Checkbox
                label={t('hostKey.confirm')}
                checked={value.length > 0 && value.every((key) => found.includes(key))}
                onCheckedChange={(checked) => onChange(checked ? found : [])}
              />
            </div>
          </>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  )
}
