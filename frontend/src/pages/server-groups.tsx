import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Group } from '@/api/types'
import { Can, useCan } from '@/app/session'
import { Button, IconButton } from '@/components/ui/button'
import { ConfirmDialog, Dialog } from '@/components/ui/dialog'
import { Field, FormError } from '@/components/ui/field'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable, type Column } from '@/components/ui/table'
import { toast } from '@/components/ui/toast'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'
import { ServerTabs } from './servers'

export default function ServerGroupsPage() {
  const { t } = useTranslation()
  const groups = useQuery(queries.groups())
  const canEdit = useCan('admin')
  const [editing, setEditing] = useState<Group | 'new' | null>(null)
  const [removing, setRemoving] = useState<Group | null>(null)
  const grants = useQuery({ ...queries.grants(), enabled: removing !== null })
  const remove = useAction({
    action: (group: Group) => api.delete('/api/groups/{group_id}', { path: { group_id: group.id } }),
    success: t('group.deleted'),
    refresh: ['groups', 'servers', 'grants', 'agents'],
  })
  const affected = [...new Set(grants.data?.filter((grant) => grant.group?.id === removing?.id).map((grant) => grant.agent.name))]
  const add = (
    <Button variant="primary" onClick={() => setEditing('new')} icon={<Plus className="size-4" aria-hidden />}>
      {t('group.add')}
    </Button>
  )
  const columns: Column<Group>[] = [
    { id: 'name', header: t('group.name'), phone: 'title', cell: (row) => <span className="font-medium">{row.name}</span> },
    { id: 'description', header: t('group.description'), cell: (row) => row.description || '–' },
    {
      id: 'servers',
      header: t('nav.servers'),
      cell: (row) =>
        row.servers.length ? (
          <span className="flex flex-wrap gap-x-3">
            {row.servers.map((server) => (
              <Link key={server.id} to={`/servers/${server.id}`} className="link min-h-6">
                {server.name}
              </Link>
            ))}
          </span>
        ) : (
          t('group.noServers')
        ),
    },
  ]
  if (canEdit) {
    columns.push({
      id: 'actions',
      header: t('common.actions'),
      phone: 'corner',
      align: 'right',
      cell: (row) => (
        <span className="inline-flex">
          <IconButton label={t('common.editItem', { name: row.name })} onClick={() => setEditing(row)}>
            <Pencil className="size-4" aria-hidden />
          </IconButton>
          <IconButton label={t('common.deleteItem', { name: row.name })} onClick={() => setRemoving(row)}>
            <Trash2 className="size-4" aria-hidden />
          </IconButton>
        </span>
      ),
    })
  }
  return (
    <>
      <PageHeader title={t('nav.servers')} description={t('group.listDescription')} actions={<Can role="admin">{add}</Can>} />
      <ServerTabs />
      <QueryView query={groups}>
        {(data) =>
          data.length ? (
            <DataTable label={t('server.groups')} rows={data} rowKey={(row) => row.id} columns={columns} />
          ) : (
            <EmptyState title={t('group.empty')} action={canEdit && add}>
              {t(canEdit ? 'group.emptyHint' : 'common.askAdmin')}
            </EmptyState>
          )
        }
      </QueryView>
      <Dialog
        open={editing !== null}
        onOpenChange={() => setEditing(null)}
        title={t(editing === 'new' ? 'group.addTitle' : 'group.editTitle')}
        description={t('group.membersHint')}
        footer={
          <>
            <Button onClick={() => setEditing(null)}>{t('common.cancel')}</Button>
            <Button type="submit" form="group-form" variant="primary">
              {t(editing === 'new' ? 'group.add' : 'common.save')}
            </Button>
          </>
        }
      >
        {editing && <GroupForm group={editing === 'new' ? undefined : editing} onSaved={() => setEditing(null)} />}
      </Dialog>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        title={t('group.deleteTitle', { name: removing?.name ?? '' })}
        description={
          <>
            <p>{t('group.deleteHint')}</p>
            {affected.length > 0 && (
              <p className="mt-2 font-medium text-ink">{t('group.deleteAgents', { agents: affected.join(', ') })}</p>
            )}
          </>
        }
        action={t('group.delete')}
        onConfirm={() => removing && remove.run(removing)}
      />
    </>
  )
}

function GroupForm({ group, onSaved }: { group?: Group; onSaved: () => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const form = useForm({
    initial: { name: group?.name ?? '', description: group?.description ?? '' },
    validate: (values) => ({ name: validators(t).required(values.name) }),
    codeFields: { name_taken: 'name' },
    onSubmit: async (body) => {
      if (group) await api.put('/api/groups/{group_id}', { path: { group_id: group.id }, body })
      else await api.post('/api/groups', { body })
      await invalidate(client, 'groups', 'servers', 'grants')
      toast.success(t(group ? 'group.saved' : 'group.added', { name: body.name }))
      onSaved()
    },
  })
  return (
    <form id="group-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('group.name')} error={form.error('name')} required>
        {(props) => <Input {...props} {...form.input('name')} maxLength={80} autoFocus />}
      </Field>
      <Field label={t('group.description')} error={form.error('description')} optional>
        {(props) => <Textarea {...props} {...form.input('description')} rows={2} maxLength={1000} />}
      </Field>
    </form>
  )
}
