import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, use, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useLocation } from 'react-router'
import { api } from '@/api/client'
import { queries } from '@/api/queries'
import type { Me, Role } from '@/api/types'
import { ErrorState } from '@/components/ui/state'
import { useAction } from '@/lib/use-action'
import { SplashScreen } from './splash'

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 }

/** From above instead of the query: when a session ends, pages keep their user until they unmount. */
const SessionContext = createContext<Me | null>(null)

/** The signed-in user. Only inside the app shell. */
export function useMe(): Me {
  const me = use(SessionContext)
  if (!me) throw new Error('useMe() needs a signed-in user')
  return me
}

/** `useCan('admin')`: hide what the role cannot do, or disable it and say why. */
export function useCan(role: Role): boolean {
  return RANK[useMe().role] >= RANK[role]
}

/** Shows its children only to people with the role. */
export function Can({ role, children }: { role: Role; children: ReactNode }) {
  return useCan(role) ? children : null
}

export function useSignOut() {
  const client = useQueryClient()
  const { t } = useTranslation()
  return useAction({
    action: () => api.post('/api/auth/logout'),
    success: t('session.signedOut'),
    onDone: () => {
      client.setQueryData(queries.me().queryKey, null)
      client.removeQueries({ predicate: (query) => query.queryKey[0] !== 'me' })
    },
  })
}

/** Sends people without a session to the sign-in page and brings them back afterwards. */
export function RequireSession({ children }: { children: ReactNode }) {
  const me = useQuery(queries.me())
  const location = useLocation()
  if (me.data) return <SessionContext value={me.data}>{children}</SessionContext>
  if (me.data === null) {
    const next = location.pathname + location.search
    return <Navigate to={next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`} replace />
  }
  if (me.error) {
    return (
      <main className="mx-auto max-w-lg p-6">
        <ErrorState error={me.error} onRetry={() => void me.refetch()} />
      </main>
    )
  }
  return <SplashScreen />
}
