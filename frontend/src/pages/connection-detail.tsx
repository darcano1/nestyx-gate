import { useQuery } from '@tanstack/react-query'
import { Pencil, RotateCw, Trash2, Upload } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Vpn } from '@/api/types'
import { Can, useCan } from '@/app/session'
import { VpnStatus } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Bytes, CodeBlock, Duration, Elapsed, KeyValueList, Mono, Time } from '@/components/ui/data'
import { ConfirmDialog, SidePanel } from '@/components/ui/dialog'
import { Notice } from '@/components/ui/notice'
import { PageHeader, Section, Split } from '@/components/ui/page'
import { QueryView } from '@/components/ui/state'
import { toast } from '@/components/ui/toast'
import { FindingList, VpnFactList, VpnImport, VpnSettingsForm } from '@/components/vpn-import'
import { VPN_KIND, VpnToggle } from '@/components/vpn-toggle'
import { useAction } from '@/lib/use-action'

export default function ConnectionDetailPage() {
  const { id = '' } = useParams()
  const [deleting, setDeleting] = useState(false)
  // Traffic counters change without an event, so this page asks again every few seconds. Not while
  // deleting: the live event arrives before this page is gone, and would ask for a deleted item.
  const vpn = useQuery({ ...queries.vpn(id), refetchInterval: 5000, enabled: !deleting })
  return <QueryView query={vpn}>{(data) => <Detail vpn={data} onDeleting={setDeleting} />}</QueryView>
}

function Detail({ vpn, onDeleting }: { vpn: Vpn; onDeleting: (deleting: boolean) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const canDiagnose = useCan('operator')
  const [editing, setEditing] = useState(false)
  const [replacing, setReplacing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const remove = useAction({
    action: async () => {
      onDeleting(true)
      try {
        return await api.delete('/api/vpns/{vpn_id}', { path: { vpn_id: vpn.id } })
      } catch (error) {
        onDeleting(false)
        throw error
      }
    },
    success: t('vpn.deleted', { name: vpn.name }),
    refresh: ['vpns', 'overview'],
    onDone: () => navigate('/connections'),
  })
  const { status } = vpn
  const connected = status.state === 'up' || status.state === 'degraded'
  return (
    <>
      <PageHeader
        title={vpn.name}
        description={vpn.description}
        meta={
          <span role="status">
            <VpnStatus state={status.state} />
          </span>
        }
        back={{ to: '/connections', label: t('nav.connections') }}
        actions={
          <>
            <Can role="operator">
              <VpnToggle vpn={vpn} />
            </Can>
            <Can role="admin">
              <Button onClick={() => setEditing(true)} icon={<Pencil className="size-4" aria-hidden />}>
                {t('common.edit')}
              </Button>
              <Button onClick={() => setReplacing(true)} icon={<Upload className="size-4" aria-hidden />}>
                {t('vpn.replace.open')}
              </Button>
              <Button
                variant="danger-outline"
                onClick={() => setDeleting(true)}
                disabled={vpn.servers.length > 0}
                title={vpn.servers.length > 0 ? t('vpn.inUse') : undefined}
                icon={<Trash2 className="size-4" aria-hidden />}
              >
                {t('common.delete')}
              </Button>
            </Can>
          </>
        }
      />
      {status.message && (
        <Notice tone={status.state === 'failed' ? 'danger' : 'warn'} className="mb-6">
          {status.message}
        </Notice>
      )}
      <Split
        main={
          <>
            <Section title={t('vpn.tunnel')}>
              {connected ? (
                <KeyValueList
                  items={[
                    [t('vpn.connectedFor'), status.connected_at && <Elapsed since={status.connected_at} />],
                    [t('vpn.lastHandshake'), status.last_handshake && <Time value={status.last_handshake} />],
                    [t('vpn.received'), <Bytes key="rx" value={status.rx_bytes} />],
                    [t('vpn.sent'), <Bytes key="tx" value={status.tx_bytes} />],
                    [t('vpn.usedBy'), t('vpn.leases', { count: status.leases })],
                    [t('vpn.lifetime'), <Lifetime key="lifetime" vpn={vpn} />],
                  ]}
                />
              ) : (
                <p className="border-y border-line px-2 py-4 text-ink-2">{t('vpn.notConnected')}</p>
              )}
            </Section>
            {canDiagnose && <Diagnostics vpn={vpn} active={status.state !== 'down' && status.state !== 'unknown'} />}
            {vpn.findings.length > 0 && (
              <Section title={t('vpn.findings')}>
                <FindingList findings={vpn.findings} />
              </Section>
            )}
          </>
        }
        aside={
          <>
            <Section title={t('vpn.configuration')}>
              <KeyValueList
                className="mb-2 border-t border-line pt-3"
                items={[
                  [t('vpn.kind'), VPN_KIND[vpn.kind]],
                  [t('vpn.dnsOverride'), vpn.dns.length > 0 && <Mono>{vpn.dns.join(', ')}</Mono>],
                ]}
              />
              <VpnFactList facts={vpn.public} />
            </Section>
            <Section title={t('vpn.servers')}>
              {vpn.servers.length ? (
                <ul className="divide-y divide-line border-y border-line">
                  {vpn.servers.map((server) => (
                    <li key={server.id} className="py-2">
                      <Link to={`/servers/${server.id}`} className="link">
                        {server.name}
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="border-t border-line pt-3 text-ink-2">{t('vpn.noServers')}</p>
              )}
            </Section>
          </>
        }
      />
      <SidePanel
        open={editing}
        onOpenChange={setEditing}
        title={t('vpn.editTitle', { name: vpn.name })}
        footer={
          <>
            <Button onClick={() => setEditing(false)}>{t('common.cancel')}</Button>
            <Button type="submit" form="vpn-settings" variant="primary">
              {t('common.save')}
            </Button>
          </>
        }
      >
        <VpnSettingsForm
          id="vpn-settings"
          vpn={vpn}
          onSaved={(saved) => {
            setEditing(false)
            toast.success(t('vpn.saved', { name: saved.name }))
          }}
        />
      </SidePanel>
      <SidePanel
        open={replacing}
        onOpenChange={setReplacing}
        title={t('vpn.replace.title', { name: vpn.name })}
        description={t('vpn.replace.description')}
      >
        <Notice tone="warn" className="mb-4">
          {t('vpn.replace.warning')}
        </Notice>
        <VpnImport
          replace={vpn}
          onSaved={(saved) => {
            setReplacing(false)
            toast.success(t('vpn.replace.done', { name: saved.name }))
          }}
        />
      </SidePanel>
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t('vpn.deleteTitle', { name: vpn.name })}
        description={t('vpn.deleteHint')}
        action={t('vpn.delete')}
        typed={vpn.name}
        onConfirm={() => remove.run(undefined)}
      />
    </>
  )
}

function Lifetime({ vpn }: { vpn: Vpn }) {
  const { t } = useTranslation()
  if (vpn.always_on) return t('vpn.staysOn')
  return (
    <>
      {t('vpn.closesAfter')} <Duration seconds={vpn.idle_timeout} />
      {vpn.status.idle_since && (
        <>
          . {t('vpn.idleSince')} <Time value={vpn.status.idle_since} />
        </>
      )}
    </>
  )
}

function Diagnostics({ vpn, active }: { vpn: Vpn; active: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const diagnostics = useQuery({ ...queries.vpnDiagnostics(vpn.id), enabled: open, staleTime: 0 })
  if (!active) return null
  return (
    <Section
      title={t('vpn.diagnostics.title')}
      actions={
        <Button
          onClick={() => (open ? void diagnostics.refetch() : setOpen(true))}
          busy={open && diagnostics.isFetching}
          icon={open ? <RotateCw className="size-4" aria-hidden /> : undefined}
        >
          {t(open ? 'vpn.diagnostics.refresh' : 'vpn.diagnostics.run')}
        </Button>
      }
    >
      <p className="max-w-prose text-ink-2">{t('vpn.diagnostics.hint')}</p>
      {open && (
        <div className="mt-4 space-y-4">
          <QueryView query={diagnostics}>
            {(data) => (
              <>
                <KeyValueList
                  items={[
                    [t('vpn.diagnostics.device'), <Mono key="device">{data.device}</Mono>],
                    [t('vpn.addresses'), <Mono key="addresses">{addresses(data.addresses, data.device).join(', ') || '–'}</Mono>],
                    [t('vpn.diagnostics.routes'), <Mono key="routes">{data.routes.map((route) => String(route.dst)).join(', ') || '–'}</Mono>],
                  ]}
                />
                {data.log.length > 0 && <CodeBlock code={data.log.join('\n')} label={t('vpn.diagnostics.log')} />}
                <CodeBlock code={data.firewall} label={t('vpn.diagnostics.firewall')} />
              </>
            )}
          </QueryView>
        </div>
      )}
    </Section>
  )
}

/** Addresses of the tunnel device out of the `ip -json address` structure the API passes on. */
function addresses(interfaces: Record<string, unknown>[], device: string): string[] {
  const info = interfaces.find((item) => item.ifname === device)?.addr_info
  if (!Array.isArray(info)) return []
  return (info as { local?: string; prefixlen?: number }[])
    .filter((entry) => entry.local)
    .map((entry) => `${entry.local ?? ''}/${entry.prefixlen ?? ''}`)
}
