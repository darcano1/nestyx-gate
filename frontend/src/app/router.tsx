import type { ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { createBrowserRouter, Link, Outlet, useRouteError } from 'react-router'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page'
import { ErrorState } from '@/components/ui/state'
import { Toaster } from '@/components/ui/toast'
import { PasswordConfirmation } from './confirm-password'
import { SplashScreen } from './splash'

function Root() {
  return (
    <>
      <Outlet />
      <PasswordConfirmation />
      <Toaster />
    </>
  )
}

/** Also shown when a page file cannot be loaded, e.g. after the gateway was upgraded. */
function RouteError() {
  const error = useRouteError()
  return (
    <div className="mx-auto max-w-xl p-6">
      <ErrorState
        error={error instanceof Error ? error : new Error(String(error))}
        onRetry={() => window.location.reload()}
      />
    </div>
  )
}

function NotFound() {
  const { t } = useTranslation()
  return (
    <>
      <PageHeader title={t('notFound.title')} description={t('notFound.description')} />
      <Button asChild>
        <Link to="/">{t('notFound.action')}</Link>
      </Button>
    </>
  )
}

/** Every page is its own file and chunk; the default export is the component. */
const page = (load: () => Promise<{ default: ComponentType }>) => async () => ({ Component: (await load()).default })

export const router = createBrowserRouter([
  {
    element: <Root />,
    errorElement: <RouteError />,
    hydrateFallbackElement: <SplashScreen />,
    children: [
      { path: 'login', lazy: page(() => import('@/pages/login')) },
      { path: 'setup', lazy: page(() => import('@/pages/setup')) },
      {
        lazy: page(() => import('./shell')),
        children: [
          {
            errorElement: <RouteError />,
            children: [
              { index: true, lazy: page(() => import('@/pages/overview')) },
              { path: 'onboarding', lazy: page(() => import('@/pages/onboarding')) },
              { path: 'approvals', lazy: page(() => import('@/pages/approvals')) },
              { path: 'servers', lazy: page(() => import('@/pages/servers')) },
              { path: 'servers/groups', lazy: page(() => import('@/pages/server-groups')) },
              { path: 'servers/new', lazy: page(() => import('@/pages/server-edit')) },
              { path: 'servers/:id', lazy: page(() => import('@/pages/server-detail')) },
              { path: 'servers/:id/edit', lazy: page(() => import('@/pages/server-edit')) },
              { path: 'connections', lazy: page(() => import('@/pages/connections')) },
              { path: 'connections/new', lazy: page(() => import('@/pages/connection-import')) },
              { path: 'connections/:id', lazy: page(() => import('@/pages/connection-detail')) },
              // Each of these owns everything below its path (`/agents/*`).
              { path: 'credentials/*', lazy: page(() => import('@/pages/credentials')) },
              { path: 'agents/*', lazy: page(() => import('@/pages/agents')) },
              { path: 'policies/*', lazy: page(() => import('@/pages/policies')) },
              { path: 'workflows/*', lazy: page(() => import('@/pages/workflows')) },
              { path: 'sessions/*', lazy: page(() => import('@/pages/sessions')) },
              { path: 'jobs/*', lazy: page(() => import('@/pages/jobs')) },
              { path: 'audit/*', lazy: page(() => import('@/pages/audit')) },
              { path: 'settings/*', lazy: page(() => import('@/pages/settings')) },
              { path: '*', Component: NotFound },
            ],
          },
        ],
      },
    ],
  },
])
