import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api, ApiError } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Mode, Policy, PolicyInput, Settings } from '@/api/types'
import { useCan } from '@/app/session'
import { ModeBadge } from '@/components/states'
import { Button } from '@/components/ui/button'
import { CodeBlock, KeyValueList, Time } from '@/components/ui/data'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Field, FormError, FormSection } from '@/components/ui/field'
import { Checkbox, Input, Textarea } from '@/components/ui/input'
import { Notice } from '@/components/ui/notice'
import { PageHeader, Section } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { DataTable } from '@/components/ui/table'
import { toast } from '@/components/ui/toast'
import { templateErrors } from '@/lib/templates'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { useUnsavedGuard } from '@/lib/use-unsaved-guard'
import { lines, validators } from '@/lib/validate'

const MODES: Mode[] = ['read_only', 'restricted', 'workflows', 'full']
type Operation = 'command' | 'upload' | 'workflow' | 'session'

export function PolicyNew() {
  const { t } = useTranslation()
  const canEdit = useCan('admin')
  const settings = useQuery(queries.settings())
  return (
    <>
      <PageHeader title={t('policy.add')} back={{ to: '/policies', label: t('nav.policies') }} />
      {canEdit ? (
        <QueryView query={settings}>{(data) => <PolicyForm settings={data} />}</QueryView>
      ) : (
        <Notice tone="warn">{t('common.adminOnly')}</Notice>
      )}
    </>
  )
}

export function PolicyEdit() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const canEdit = useCan('admin')
  const [deleting, setDeleting] = useState(false)
  const policies = useQuery({ ...queries.policies(), enabled: !deleting })
  const settings = useQuery(queries.settings())
  return (
    <QueryView query={policies}>
      {(data) => {
        const policy = data.find((item) => item.id === id)
        if (!policy) {
          return (
            <EmptyState
              title={t('notFound.title')}
              action={
                <Button asChild>
                  <Link to="/policies">{t('nav.policies')}</Link>
                </Button>
              }
            >
              {t('notFound.description')}
            </EmptyState>
          )
        }
        return (
          <>
            <PageHeader
              title={policy.name}
              meta={<ModeBadge mode={policy.mode} />}
              back={{ to: '/policies', label: t('nav.policies') }}
              actions={canEdit && <DeletePolicy policy={policy} onDeleting={setDeleting} />}
            />
            {canEdit ? (
              <>
                {policy.grants > 0 && <Notice className="mb-6">{t('policy.changeAffects', { count: policy.grants })}</Notice>}
                <QueryView query={settings}>
                  {(values) => <PolicyForm key={policy.id} policy={policy} settings={values} />}
                </QueryView>
              </>
            ) : (
              <ReadOnly policy={policy} />
            )}
            <Usage policy={policy} />
          </>
        )
      }}
    </QueryView>
  )
}

function DeletePolicy({ policy, onDeleting }: { policy: Policy; onDeleting: (value: boolean) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const remove = useAction({
    action: async () => {
      onDeleting(true)
      try {
        return await api.delete('/api/policies/{policy_id}', { path: { policy_id: policy.id } })
      } catch (error) {
        onDeleting(false)
        throw error
      }
    },
    success: t('policy.deleted', { name: policy.name }),
    refresh: ['policies', 'grants'],
    onDone: () => navigate('/policies'),
  })
  return (
    <>
      <Button
        variant="danger-outline"
        disabled={policy.grants > 0}
        title={policy.grants > 0 ? t('policy.inUse') : undefined}
        onClick={() => setOpen(true)}
        icon={<Trash2 className="size-4" aria-hidden />}
      >
        {t('policy.delete')}
      </Button>
      {policy.grants > 0 && <p className="basis-full text-sm text-ink-3">{t('policy.inUse')}</p>}
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={t('policy.deleteTitle', { name: policy.name })}
        description={t('policy.deleteHint')}
        action={t('policy.delete')}
        onConfirm={() => remove.run(undefined)}
      />
    </>
  )
}

/** The rule to store: full access always includes uploads, read-only never does. */
const uploadsOf = ({ mode, upload }: { mode: Mode; upload: boolean }) =>
  upload && mode !== 'full' && mode !== 'read_only'

/** Which operations the mode can do at all, and so can require a person for. */
function operations(mode: Mode, uploads: boolean): Operation[] {
  const all: [Operation, boolean][] = [
    ['command', mode === 'restricted' || mode === 'full'],
    ['upload', mode === 'full' || uploads],
    ['workflow', mode === 'workflows' || mode === 'full'],
    ['session', mode === 'full'],
  ]
  return all.filter(([, possible]) => possible).map(([name]) => name)
}

function PolicyForm({ policy, settings }: { policy?: Policy; settings: Settings }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const navigate = useNavigate()
  const check = validators(t)
  const group = useId()
  const rules = policy?.rules
  const form = useForm({
    initial: {
      name: policy?.name ?? '',
      description: policy?.description ?? '',
      mode: policy?.mode ?? 'read_only',
      commands: rules?.allowed_commands?.join('\n') ?? '',
      paths: rules?.allowed_paths?.join('\n') ?? '',
      upload: rules?.allow_upload ?? false,
      approval: rules?.require_approval ?? [],
      command_seconds: String(rules?.max_command_seconds ?? 600),
      job_seconds: String(rules?.max_job_seconds ?? 14_400),
    },
    validate: (values) => ({
      name: check.required(values.name),
      commands:
        values.mode !== 'restricted'
          ? undefined
          : !lines(values.commands).length
            ? t('onboarding.access.needCommand')
            : templateErrors(values.commands, t).join('\n') || undefined,
      paths:
        lines(values.paths).map(check.path).find(Boolean) ??
        (uploadsOf(values) && !lines(values.paths).length ? t('policy.uploadNeedsPath') : undefined),
      command_seconds: check.number(values.command_seconds, 5, 3600),
      job_seconds: check.number(values.job_seconds, 60, 172_800),
    }),
    codeFields: { name_taken: 'name' },
    onSubmit: async (values) => {
      const uploads = uploadsOf(values)
      const body: PolicyInput = {
        name: values.name,
        description: values.description,
        mode: values.mode,
        rules: {
          allowed_commands: values.mode === 'restricted' ? lines(values.commands) : [],
          allowed_paths: lines(values.paths),
          allow_upload: uploads,
          require_approval: values.approval.filter((item) => operations(values.mode, uploads).includes(item)),
          max_command_seconds: Number(values.command_seconds),
          max_job_seconds: Number(values.job_seconds),
        },
      }
      const saved = await (
        policy
          ? api.put('/api/policies/{policy_id}', { path: { policy_id: policy.id }, body })
          : api.post('/api/policies', { body })
      ).catch((error: unknown) => {
        // Put what the gateway says about the rules on the matching control.
        if (!(error instanceof ApiError)) throw error
        const names: Record<string, string> = {
          'rules.allowed_commands': 'commands',
          'rules.allowed_paths': 'paths',
          'rules.max_command_seconds': 'command_seconds',
          'rules.max_job_seconds': 'job_seconds',
        }
        const fields = error.fields.map((item) => ({ ...item, field: names[item.field] ?? item.field }))
        throw new ApiError(error.code, error.message, error.status, fields)
      })
      guard.release()
      await invalidate(client, 'policies', 'grants', 'agents', 'executions')
      toast.success(t(policy ? 'policy.saved' : 'policy.added', { name: saved.name }))
      if (!policy) await navigate(`/policies/${saved.id}`)
      else await navigate('/policies')
    },
  })
  const guard = useUnsavedGuard(form.dirty)
  const { values } = form
  const uploads = uploadsOf(values)
  const commandErrors = form.error('commands')
  const liveErrors = values.mode === 'restricted' ? templateErrors(values.commands, t) : []
  return (
    <form {...form.formProps}>
      <FormSection title={t('server.form.identity')}>
        <Field label={t('policy.name')} error={form.error('name')} required>
          {(props) => <Input {...props} {...form.input('name')} maxLength={80} />}
        </Field>
        <Field label={t('server.description')} error={form.error('description')} optional>
          {(props) => <Textarea {...props} {...form.input('description')} rows={2} maxLength={1000} />}
        </Field>
      </FormSection>

      <FormSection title={t('server.mode')} description={t('policy.modeHint')}>
        <fieldset>
          <legend className="sr-only">{t('server.mode')}</legend>
          <div className="divide-y divide-line border-y border-line">
            {MODES.map((mode) => {
              const locked = mode === 'full' && !settings.full_access_enabled && policy?.mode !== 'full'
              return (
                <label key={mode} className={`flex items-start gap-3 py-3 ${locked ? 'text-ink-3' : 'cursor-pointer'}`}>
                  <input
                    type="radio"
                    name={group}
                    value={mode}
                    checked={values.mode === mode}
                    disabled={locked}
                    onChange={() => form.set('mode', mode)}
                    aria-describedby={`${group}-${mode}`}
                    className="mt-0.5 size-4 shrink-0 accent-accent"
                  />
                  <span className="min-w-0">
                    <span className="block font-medium">{t(`mode.${mode}`)}</span>
                    <span id={`${group}-${mode}`} className="block text-sm text-ink-2">
                      {t(`policy.modes.${mode}`)}
                    </span>
                  </span>
                </label>
              )
            })}
          </div>
        </fieldset>
        {!settings.full_access_enabled && (
          <Notice tone={values.mode === 'full' ? 'warn' : 'info'}>
            {t('policy.fullOff')}{' '}
            <Link className="link" to="/settings">
              {t('policy.openSettings')}
            </Link>
          </Notice>
        )}
        {values.mode === 'full' && (
          <Notice tone="danger" title={t('policy.fullTitle')}>
            {t('policy.fullWarning')}
          </Notice>
        )}
      </FormSection>

      {values.mode === 'restricted' && (
        <FormSection title={t('onboarding.access.commands')} description={t('policy.commandsWarning')}>
          <Field label={t('onboarding.access.commands')} hint={t('policy.commandsHint')} required>
            {(props) => (
              <Textarea
                {...props}
                {...form.input('commands')}
                aria-invalid={commandErrors || liveErrors.length ? true : undefined}
                mono
                rows={8}
                wrap="off"
                autoCapitalize="none"
                placeholder={'systemctl status {word}\njournalctl -u {word} -n {int}'}
              />
            )}
          </Field>
          <div role="status">
            {(liveErrors.length > 0 || commandErrors) && (
              <ul className="space-y-1 text-sm text-danger">
                {(liveErrors.length ? liveErrors : [commandErrors]).map((message) => (
                  <li key={message}>{message}</li>
                ))}
              </ul>
            )}
          </div>
          <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
            {(
              [
                ['{word}', 'word'],
                ['{int}', 'int'],
                ['{path}', 'path'],
                ['{a|b}', 'choice'],
              ] as const
            ).map(([code, key]) => (
              <div key={key} className="contents">
                <dt className="font-mono">{code}</dt>
                <dd className="text-ink-2">{t(`policy.placeholder.${key}`)}</dd>
              </div>
            ))}
          </dl>
        </FormSection>
      )}

      <FormSection title={t('policy.files')} description={t(values.mode === 'full' ? 'policy.filesFullHint' : 'policy.filesHint')}>
        <Field label={t('policy.paths')} hint={t('policy.pathsHint')} error={form.error('paths')} optional>
          {(props) => <Textarea {...props} {...form.input('paths')} mono rows={4} placeholder="/var/log" />}
        </Field>
        {values.mode === 'full' ? (
          <p className="text-ink-2">{t('policy.fullUploads')}</p>
        ) : (
          values.mode !== 'read_only' && (
            <Checkbox
              label={t('policy.upload')}
              hint={t('policy.uploadHint')}
              checked={values.upload}
              onCheckedChange={(checked) => form.set('upload', checked)}
            />
          )
        )}
      </FormSection>

      <FormSection title={t('policy.approval')} description={t('policy.approvalHint')}>
        {operations(values.mode, uploads).length ? (
          <div>
            {operations(values.mode, uploads).map((operation) => (
              <Checkbox
                key={operation}
                label={t(`policy.approve.${operation}`)}
                checked={values.approval.includes(operation)}
                onCheckedChange={(checked) =>
                  form.set(
                    'approval',
                    checked ? [...values.approval, operation] : values.approval.filter((item) => item !== operation),
                  )
                }
              />
            ))}
          </div>
        ) : (
          <p className="text-ink-2">{t('policy.nothingToApprove')}</p>
        )}
      </FormSection>

      <FormSection title={t('policy.limits')}>
        <Field label={t('policy.commandSeconds')} hint={t('policy.commandSecondsHint')} error={form.error('command_seconds')}>
          {(props) => <Input {...props} {...form.input('command_seconds')} inputMode="numeric" />}
        </Field>
        <Field label={t('policy.jobSeconds')} hint={t('policy.jobSecondsHint')} error={form.error('job_seconds')}>
          {(props) => <Input {...props} {...form.input('job_seconds')} inputMode="numeric" />}
        </Field>
      </FormSection>

      <div className="sticky bottom-0 z-20 -mx-4 space-y-2 border-t border-line bg-canvas px-4 py-3 md:-mx-8 md:px-8">
        <FormError message={form.formError} />
        <div className="flex flex-wrap justify-end gap-2">
          <Button asChild>
            <Link to="/policies">{t('common.cancel')}</Link>
          </Button>
          <Button type="submit" variant="primary" busy={form.pending}>
            {t(policy ? 'common.save' : 'policy.create')}
          </Button>
        </div>
      </div>
      {guard.dialog}
    </form>
  )
}

function ReadOnly({ policy }: { policy: Policy }) {
  const { t } = useTranslation()
  const { rules } = policy
  return (
    <div className="mb-8 max-w-3xl space-y-4">
      <p className="text-ink-2">{t(`policy.modes.${policy.mode}`)}</p>
      <KeyValueList
        items={[
          [t('server.description'), policy.description],
          [t('policy.paths'), rules.allowed_paths?.length ? <span className="font-mono text-sm">{rules.allowed_paths.join(', ')}</span> : null],
          [t('policy.approval'), rules.require_approval?.length ? rules.require_approval.map((item) => t(`approval.operations.${item}`)).join(', ') : t('policy.noApproval')],
          [t('policy.commandSeconds'), String(rules.max_command_seconds)],
          [t('policy.jobSeconds'), String(rules.max_job_seconds)],
          [t('server.updatedAt'), <Time key="updated" value={policy.updated_at} />],
        ]}
      />
      {rules.allowed_commands && rules.allowed_commands.length > 0 && (
        <CodeBlock code={rules.allowed_commands.join('\n')} label={t('onboarding.access.commands')} />
      )}
    </div>
  )
}

function Usage({ policy }: { policy: Policy }) {
  const { t } = useTranslation()
  const grants = useQuery(queries.grants())
  return (
    <div className="mt-8">
      <Section title={t('policy.usedBy')}>
        <QueryView query={grants}>
          {(data) => {
            const rows = data.filter((grant) => grant.policy.id === policy.id)
            if (!rows.length) return <p className="border-y border-line px-2 py-4 text-ink-2">{t('policy.unused')}</p>
            return (
              <DataTable
                label={t('policy.usedBy')}
                rows={rows}
                rowKey={(row) => row.id}
                columns={[
                  {
                    id: 'agent',
                    header: t('execution.agent'),
                    phone: 'title',
                    cell: (row) => (
                      <Link className="link font-medium" to={`/agents/${row.agent.id}`}>
                        {row.agent.name}
                      </Link>
                    ),
                  },
                  {
                    id: 'scope',
                    header: t('agent.access.scope'),
                    cell: (row) => (row.group ? t('server.throughGroup', { name: row.group.name }) : row.server?.name),
                  },
                  {
                    id: 'expires',
                    header: t('server.accessEnds'),
                    cell: (row) => (row.expires_at ? <Time value={row.expires_at} /> : t('server.never')),
                  },
                ]}
              />
            )
          }}
        </QueryView>
      </Section>
    </div>
  )
}
