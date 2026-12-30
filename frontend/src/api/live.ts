import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { queries, type Resource } from './queries'

/** What to reload for each event type; audit events also name the resource in their action. */
const BY_TYPE: Record<string, Resource[]> = {
  execution: ['executions', 'overview', 'agents'],
  approval: ['approvals', 'overview'],
  audit: ['audit', 'overview'],
  vpn: ['vpns', 'overview'],
}
const BY_ACTION: Record<string, Resource[]> = {
  server: ['servers', 'groups', 'vpns', 'credentials'],
  group: ['groups', 'servers', 'grants'],
  credential: ['credentials'],
  vpn: ['vpns'],
  agent: ['agents', 'grants'],
  policy: ['policies', 'grants'],
  grant: ['grants', 'agents', 'policies'],
  workflow: ['workflows'],
  settings: ['settings'],
  user: ['users'],
}

export type LiveState = 'connecting' | 'live' | 'lost'

/** Follows /api/events and reloads what changed. Mounted once, by the app shell. */
export function useLiveUpdates(): LiveState {
  const client = useQueryClient()
  const [state, setState] = useState<LiveState>('connecting')

  useEffect(() => {
    let source: EventSource | undefined
    let retry: ReturnType<typeof setTimeout> | undefined
    let flush: ReturnType<typeof setTimeout> | undefined
    let missed = false
    const dirty = new Set<Resource>()

    const mark = (resources: Resource[] = []) => {
      for (const resource of resources) dirty.add(resource)
      // One agent request causes several events; reload once for all of them.
      flush ??= setTimeout(() => {
        flush = undefined
        for (const resource of dirty) void client.invalidateQueries({ queryKey: [resource] })
        dirty.clear()
      }, 200)
    }

    const connect = () => {
      source = new EventSource('/api/events')
      source.onopen = () => {
        setState('live')
        if (missed) void client.invalidateQueries({ predicate: (query) => query.queryKey[0] !== 'me' })
        missed = false
      }
      source.onmessage = (message: MessageEvent<string>) => {
        const event = JSON.parse(message.data) as { type: string; action?: string }
        if (event.type === 'system') {
          void client.invalidateQueries({ predicate: (query) => query.queryKey[0] !== 'me' })
          return
        }
        mark(BY_TYPE[event.type])
        if (event.action) mark(BY_ACTION[event.action.split('.')[0] ?? ''])
      }
      source.onerror = () => {
        missed = true
        setState('lost')
        if (source?.readyState !== EventSource.CLOSED) return // The browser reconnects by itself.
        // Refused: either the session ended (then `me` becomes null) or the gateway is down.
        void client.query({ ...queries.me(), staleTime: 0 }).catch(() => undefined)
        retry = setTimeout(connect, 4000)
      }
    }
    connect()
    return () => {
      source?.close()
      clearTimeout(retry)
      clearTimeout(flush)
    }
  }, [client])

  return state
}
