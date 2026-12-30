import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { queries } from '@/api/queries'
import type { Server } from '@/api/types'
import { useCan } from '@/app/session'
import { ServerForm } from '@/components/server-form'
import { Button } from '@/components/ui/button'
import { Notice } from '@/components/ui/notice'
import { PageHeader } from '@/components/ui/page'
import { ListSkeleton, QueryView } from '@/components/ui/state'
import { toast } from '@/components/ui/toast'

/** /servers/new and /servers/:id/edit */
export default function ServerEditPage() {
  const { id } = useParams()
  return id ? <EditServer id={id} /> : <Editor />
}

function EditServer({ id }: { id: string }) {
  // Not reloaded while open: live updates must not replace what someone is typing.
  const server = useQuery({ ...queries.server(id), staleTime: Infinity, refetchOnMount: 'always' })
  if (server.isFetching && !server.isFetchedAfterMount) return <ListSkeleton />
  return <QueryView query={server}>{(data) => <Editor server={data} />}</QueryView>
}

function Editor({ server }: { server?: Server }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const canEdit = useCan('admin')
  const back = server ? `/servers/${server.id}` : '/servers'
  return (
    <>
      <PageHeader
        title={server ? t('server.form.editTitle', { name: server.alias }) : t('server.add')}
        description={server ? undefined : t('server.form.addDescription')}
        back={{ to: back, label: server?.alias ?? t('nav.servers') }}
      />
      {canEdit ? (
        <ServerForm
          server={server}
          onSaved={(saved) => {
            toast.success(t(server ? 'server.saved' : 'server.added', { name: saved.alias }))
            void navigate(`/servers/${saved.id}`)
          }}
          secondary={
            <Button variant="quiet" asChild>
              <Link to={back}>{t('common.cancel')}</Link>
            </Button>
          }
        />
      ) : (
        <Notice tone="warn">{t('common.adminOnly')}</Notice>
      )}
    </>
  )
}
