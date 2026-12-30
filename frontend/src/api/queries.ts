import { queryOptions, type QueryClient } from '@tanstack/react-query'
import { api, ApiError, setCsrfToken } from './client'
import type { paths } from './schema'

export type ExecutionFilter = NonNullable<paths['/api/executions']['get']['parameters']['query']>
export type AuditFilter = NonNullable<paths['/api/audit']['get']['parameters']['query']>

/**
 * All reads. Use as `useQuery(queries.servers())`; the first key element is what live events and
 * mutations invalidate, so keep it equal to the resource name.
 */
export const queries = {
  setup: () => queryOptions({ queryKey: ['setup'], queryFn: () => api.get('/api/setup'), staleTime: 0 }),
  me: () =>
    queryOptions({
      queryKey: ['me'],
      staleTime: Infinity,
      queryFn: async () => {
        try {
          const me = await api.get('/api/auth/me')
          setCsrfToken(me.csrf_token)
          return me
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) return null
          throw error
        }
      },
    }),
  overview: () => queryOptions({ queryKey: ['overview'], queryFn: () => api.get('/api/overview') }),
  servers: () => queryOptions({ queryKey: ['servers'], queryFn: () => api.get('/api/servers') }),
  server: (server_id: string) =>
    queryOptions({
      queryKey: ['servers', server_id],
      queryFn: () => api.get('/api/servers/{server_id}', { path: { server_id } }),
    }),
  groups: () => queryOptions({ queryKey: ['groups'], queryFn: () => api.get('/api/groups') }),
  credentials: () => queryOptions({ queryKey: ['credentials'], queryFn: () => api.get('/api/credentials') }),
  vpns: () => queryOptions({ queryKey: ['vpns'], queryFn: () => api.get('/api/vpns') }),
  vpn: (vpn_id: string) =>
    queryOptions({
      queryKey: ['vpns', vpn_id],
      queryFn: () => api.get('/api/vpns/{vpn_id}', { path: { vpn_id } }),
    }),
  vpnDiagnostics: (vpn_id: string) =>
    queryOptions({
      queryKey: ['vpns', vpn_id, 'diagnostics'],
      queryFn: () => api.get('/api/vpns/{vpn_id}/diagnostics', { path: { vpn_id } }),
    }),
  agents: () => queryOptions({ queryKey: ['agents'], queryFn: () => api.get('/api/agents') }),
  agent: (agent_id: string) =>
    queryOptions({
      queryKey: ['agents', agent_id],
      queryFn: () => api.get('/api/agents/{agent_id}', { path: { agent_id } }),
    }),
  agentAccess: (agent_id: string) =>
    queryOptions({
      queryKey: ['agents', agent_id, 'access'],
      queryFn: () => api.get('/api/agents/{agent_id}/access', { path: { agent_id } }),
    }),
  policies: () => queryOptions({ queryKey: ['policies'], queryFn: () => api.get('/api/policies') }),
  grants: () => queryOptions({ queryKey: ['grants'], queryFn: () => api.get('/api/grants') }),
  workflows: () => queryOptions({ queryKey: ['workflows'], queryFn: () => api.get('/api/workflows') }),
  approvals: () => queryOptions({ queryKey: ['approvals'], queryFn: () => api.get('/api/approvals') }),
  executions: (query: ExecutionFilter = {}) =>
    queryOptions({ queryKey: ['executions', query], queryFn: () => api.get('/api/executions', { query }) }),
  execution: (execution_id: string) =>
    queryOptions({
      queryKey: ['executions', execution_id],
      queryFn: () => api.get('/api/executions/{execution_id}', { path: { execution_id } }),
    }),
  audit: (query: AuditFilter = {}) =>
    queryOptions({ queryKey: ['audit', query], queryFn: () => api.get('/api/audit', { query }) }),
  settings: () => queryOptions({ queryKey: ['settings'], queryFn: () => api.get('/api/settings') }),
  users: () => queryOptions({ queryKey: ['users'], queryFn: () => api.get('/api/users') }),
  clientConfigs: () =>
    queryOptions({
      queryKey: ['client-configs'],
      queryFn: () => api.get('/api/client-configs'),
      staleTime: Infinity,
    }),
}

export type Resource = keyof typeof queries | 'client-configs'

export function invalidate(client: QueryClient, ...resources: Resource[]) {
  return Promise.all(resources.map((resource) => client.invalidateQueries({ queryKey: [resource] })))
}
