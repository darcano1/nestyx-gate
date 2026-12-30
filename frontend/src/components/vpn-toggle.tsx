import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import type { Vpn } from '@/api/types'
import { useAction } from '@/lib/use-action'
import { Button } from './ui/button'
import { ConfirmDialog } from './ui/dialog'

export const VPN_KIND = { wireguard: 'WireGuard', openvpn: 'OpenVPN' }

/** Connects or disconnects. A tunnel that carries work is only cut after a second question. */
export function VpnToggle({ vpn }: { vpn: Vpn }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const connect = useAction({
    action: () => api.post('/api/vpns/{vpn_id}/connect', { path: { vpn_id: vpn.id } }),
    success: t('vpn.connected', { name: vpn.name }),
    refresh: ['vpns', 'overview'],
  })
  const disconnect = useAction({
    action: (force: boolean) => api.post('/api/vpns/{vpn_id}/disconnect', { path: { vpn_id: vpn.id }, body: { force } }),
    success: (after) => (after.status.state === 'down' ? t('vpn.disconnected', { name: vpn.name }) : undefined),
    refresh: ['vpns', 'overview', 'executions'],
  })
  const { state, leases } = vpn.status
  if (state === 'down' || state === 'failed' || state === 'unknown') {
    return (
      <Button busy={connect.pending} disabled={state === 'unknown'} onClick={() => connect.start(undefined)}>
        {t(state === 'failed' ? 'vpn.reconnect' : 'vpn.connect')}
      </Button>
    )
  }
  return (
    <>
      <Button busy={disconnect.pending} onClick={() => (leases > 0 ? setAsking(true) : disconnect.start(false))}>
        {t('vpn.disconnect')}
      </Button>
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('vpn.disconnectTitle', { name: vpn.name })}
        description={t('vpn.disconnectHint', { count: leases })}
        action={t('vpn.disconnect')}
        onConfirm={() => disconnect.run(true)}
      />
    </>
  )
}
