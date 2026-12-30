import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { Parameter, Server, Step, Workflow, WorkflowInput } from '@/api/types'
import { useCan } from '@/app/session'
import { ExecutionTable } from '@/components/executions'
import { Button, IconButton } from '@/components/ui/button'
import { CodeBlock, Duration, KeyValueList, Mono } from '@/components/ui/data'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Field, FormError, FormSection } from '@/components/ui/field'
import { Checkbox, Input, Textarea } from '@/components/ui/input'
import { MultiSelect } from '@/components/ui/multi-select'
import { Notice } from '@/components/ui/notice'
import { PageHeader, Section } from '@/components/ui/page'
import { EmptyState, QueryView } from '@/components/ui/state'
import { toast } from '@/components/ui/toast'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { useUnsavedGuard } from '@/lib/use-unsaved-guard'
import { validators } from '@/lib/validate'

/** The default of the gateway: one word without spaces or shell characters. */
const DEFAULT_PATTERN = '[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,127}'
const PARAMETER_NAME = /^[A-Za-z][A-Za-z0-9_]{0,39}$/

export function WorkflowNew() {
  const { t } = useTranslation()
  const canEdit = useCan('admin')
  const servers = useQuery(queries.servers())
  return (
    <>
      <PageHeader title={t('workflow.add')} back={{ to: '/workflows', label: t('nav.workflows') }} />
      {canEdit ? (
        <QueryView query={servers}>{(data) => <WorkflowForm servers={data} />}</QueryView>
      ) : (
        <Notice tone="warn">{t('common.adminOnly')}</Notice>
      )}
    </>
  )
}

export function WorkflowEdit() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const canEdit = useCan('admin')
  const [deleting, setDeleting] = useState(false)
  const workflows = useQuery({ ...queries.workflows(), enabled: !deleting })
  const servers = useQuery(queries.servers())
  return (
    <QueryView query={workflows}>
      {(data) => {
        const workflow = data.find((item) => item.id === id)
        if (!workflow) {
          return (
            <EmptyState
              title={t('notFound.title')}
              action={
                <Button asChild>
                  <Link to="/workflows">{t('nav.workflows')}</Link>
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
              title={workflow.name}
              back={{ to: '/workflows', label: t('nav.workflows') }}
              actions={canEdit && <DeleteWorkflow workflow={workflow} onDeleting={setDeleting} />}
            />
            <Runs workflow={workflow} />
            {canEdit ? (
              <QueryView query={servers}>
                {(list) => <WorkflowForm key={workflow.id} workflow={workflow} servers={list} />}
              </QueryView>
            ) : (
              <ReadOnly workflow={workflow} />
            )}
          </>
        )
      }}
    </QueryView>
  )
}

function Runs({ workflow }: { workflow: Workflow }) {
  const { t } = useTranslation()
  const runs = useQuery(queries.executions({ kind: ['workflow'], limit: 200 }))
  const items = runs.data?.items.filter((item) => item.workflow_id === workflow.id).slice(0, 5)
  if (!items?.length) return null
  return (
    <Section title={t('workflow.recentRuns')}>
      <ExecutionTable label={t('workflow.recentRuns')} executions={items} />
    </Section>
  )
}

function DeleteWorkflow({ workflow, onDeleting }: { workflow: Workflow; onDeleting: (value: boolean) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const remove = useAction({
    action: async () => {
      onDeleting(true)
      try {
        return await api.delete('/api/workflows/{workflow_id}', { path: { workflow_id: workflow.id } })
      } catch (error) {
        onDeleting(false)
        throw error
      }
    },
    success: t('workflow.deleted', { name: workflow.name }),
    refresh: ['workflows'],
    onDone: () => navigate('/workflows'),
  })
  return (
    <>
      <Button variant="danger-outline" onClick={() => setOpen(true)} icon={<Trash2 className="size-4" aria-hidden />}>
        {t('workflow.delete')}
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={t('workflow.deleteTitle', { name: workflow.name })}
        description={t('workflow.deleteHint')}
        action={t('workflow.delete')}
        onConfirm={() => remove.run(undefined)}
      />
    </>
  )
}

interface StepDraft {
  key: number
  name: string
  command: string
  continue_on_error: boolean
}
interface ParameterDraft {
  key: number
  name: string
  description: string
  pattern: string
  required: boolean
  value: string
}

let nextKey = 0
const stepDraft = (step?: Step): StepDraft => ({
  key: ++nextKey,
  name: step?.name ?? '',
  command: step?.command ?? '',
  continue_on_error: step?.continue_on_error ?? false,
})
const parameterDraft = (parameter?: Parameter): ParameterDraft => ({
  key: ++nextKey,
  name: parameter?.name ?? '',
  description: parameter?.description ?? '',
  pattern: parameter?.pattern ?? DEFAULT_PATTERN,
  required: parameter ? parameter.default === null || parameter.default === undefined : true,
  value: parameter?.default ?? '',
})

function WorkflowForm({ workflow, servers }: { workflow?: Workflow; servers: Server[] }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const navigate = useNavigate()
  const check = validators(t)
  const [moved, setMoved] = useState('')
  // Errors of one step or parameter are keyed by its position and field.
  const [detail, setDetail] = useState<Record<string, string | undefined>>({})
  const list = useRef<HTMLOListElement>(null)
  const form = useForm({
    initial: {
      name: workflow?.name ?? '',
      description: workflow?.description ?? '',
      directory: workflow?.directory ?? '',
      timeout: String(workflow?.timeout ?? 1800),
      server_ids: workflow?.servers.map((server) => server.id) ?? [],
      steps: workflow ? workflow.steps.map(stepDraft) : [stepDraft()],
      parameters: (workflow?.parameters ?? []).map(parameterDraft),
    },
    validate: (values) => {
      const found: Record<string, string | undefined> = {}
      values.steps.forEach((step) => {
        found[`${step.key}.name`] = check.required(step.name)
        found[`${step.key}.command`] = check.required(step.command)
      })
      const seen = new Set<string>()
      values.parameters.forEach((parameter) => {
        const name = parameter.name.toLowerCase()
        found[`${parameter.key}.name`] = !PARAMETER_NAME.test(parameter.name)
          ? t('workflow.parameter.nameRule')
          : seen.has(name)
            ? t('workflow.parameter.duplicate')
            : undefined
        seen.add(name)
      })
      setDetail(found)
      return {
        name: check.required(values.name),
        directory: values.directory.trim() ? check.path(values.directory) : undefined,
        timeout: check.number(values.timeout, 10, 172_800),
        steps: !values.steps.length
          ? t('workflow.needStep')
          : values.steps.some((step) => found[`${step.key}.name`] || found[`${step.key}.command`])
            ? t('workflow.fixSteps')
            : undefined,
        parameters: values.parameters.some((parameter) => found[`${parameter.key}.name`])
          ? t('workflow.fixParameters')
          : undefined,
      }
    },
    codeFields: { name_taken: 'name' },
    onSubmit: async (values) => {
      const body: WorkflowInput = {
        name: values.name,
        description: values.description,
        directory: values.directory.trim() || null,
        timeout: Number(values.timeout),
        server_ids: values.server_ids,
        steps: values.steps.map(({ name, command, continue_on_error }) => ({ name, command, continue_on_error })),
        parameters: values.parameters.map(({ name, description, pattern, required, value }) => ({
          name,
          description,
          pattern,
          default: required ? null : value,
        })),
      }
      const saved = workflow
        ? await api.put('/api/workflows/{workflow_id}', { path: { workflow_id: workflow.id }, body })
        : await api.post('/api/workflows', { body })
      guard.release()
      await invalidate(client, 'workflows')
      toast.success(t(workflow ? 'workflow.saved' : 'workflow.added', { name: saved.name }))
      await navigate('/workflows')
    },
  })
  const guard = useUnsavedGuard(form.dirty)
  const { values } = form
  const setStep = (key: number, patch: Partial<StepDraft>) =>
    form.set('steps', values.steps.map((step) => (step.key === key ? { ...step, ...patch } : step)))
  const setParameter = (key: number, patch: Partial<ParameterDraft>) =>
    form.set('parameters', values.parameters.map((item) => (item.key === key ? { ...item, ...patch } : item)))
  const move = (index: number, by: -1 | 1) => {
    const steps = [...values.steps]
    const [step] = steps.splice(index, 1)
    if (!step) return
    const target = index + by
    steps.splice(target, 0, step)
    form.set('steps', steps)
    setMoved(t('workflow.movedTo', { position: target + 1 }))
    // Keep the focus on the moved step; at an end, on the arrow that still works.
    const direction = target === 0 ? 'down' : target === steps.length - 1 ? 'up' : by < 0 ? 'up' : 'down'
    requestAnimationFrame(() => list.current?.querySelector<HTMLElement>(`[data-move="${step.key}-${direction}"]`)?.focus())
  }

  return (
    <form {...form.formProps}>
      <FormSection title={t('server.form.identity')}>
        <Field label={t('workflow.name')} hint={t('workflow.nameHint')} error={form.error('name')} required>
          {(props) => <Input {...props} {...form.input('name')} maxLength={80} />}
        </Field>
        <Field label={t('server.description')} hint={t('workflow.descriptionHint')} error={form.error('description')} optional>
          {(props) => <Textarea {...props} {...form.input('description')} rows={2} maxLength={2000} />}
        </Field>
      </FormSection>

      <FormSection title={t('workflow.where')} description={t('workflow.whereHint')}>
        <Field label={t('nav.servers')} hint={t('workflow.serversHint')} error={form.error('server_ids')}>
          {(props) => (
            <MultiSelect
              {...props}
              options={servers.map((server) => ({ id: server.id, name: server.alias }))}
              value={values.server_ids}
              onChange={(value) => form.set('server_ids', value)}
              placeholder={t('workflow.chooseServers')}
            />
          )}
        </Field>
        <Field label={t('workflow.directory')} error={form.error('directory')} optional>
          {(props) => <Input {...props} {...form.input('directory')} mono placeholder="/srv/app" />}
        </Field>
        <Field label={t('workflow.timeout')} hint={t('workflow.timeoutHint')} error={form.error('timeout')}>
          {(props) => <Input {...props} {...form.input('timeout')} inputMode="numeric" />}
        </Field>
      </FormSection>

      <FormSection title={t('workflow.parameters')} description={t('workflow.parametersHint')}>
        {form.error('parameters') && <p className="text-sm text-danger">{form.error('parameters')}</p>}
        {values.parameters.map((parameter, index) => (
          <fieldset key={parameter.key} className="space-y-3 border-t border-line pt-3">
            <legend className="sr-only">{t('workflow.parameter.number', { number: index + 1 })}</legend>
            <div className="flex items-start gap-2">
              <Field label={t('workflow.parameter.name')} error={detail[`${parameter.key}.name`]} className="flex-1" required>
                {(props) => (
                  <Input
                    {...props}
                    mono
                    autoCapitalize="none"
                    spellCheck={false}
                    maxLength={40}
                    value={parameter.name}
                    onChange={(event) => setParameter(parameter.key, { name: event.target.value })}
                  />
                )}
              </Field>
              <IconButton
                className="mt-6"
                label={t('workflow.parameter.remove', { number: index + 1 })}
                onClick={() => form.set('parameters', values.parameters.filter((item) => item.key !== parameter.key))}
              >
                <Trash2 className="size-4" aria-hidden />
              </IconButton>
            </div>
            {PARAMETER_NAME.test(parameter.name) && (
              <p className="text-sm text-ink-3">
                {t('workflow.parameter.use')} <Mono>{`"$PARAM_${parameter.name.toUpperCase()}"`}</Mono>
              </p>
            )}
            <Field label={t('server.description')} optional>
              {(props) => (
                <Input {...props} maxLength={300} value={parameter.description} onChange={(event) => setParameter(parameter.key, { description: event.target.value })} />
              )}
            </Field>
            <Field label={t('workflow.parameter.pattern')} hint={t('workflow.parameter.patternHint')}>
              {(props) => (
                <Input {...props} mono maxLength={300} spellCheck={false} value={parameter.pattern} onChange={(event) => setParameter(parameter.key, { pattern: event.target.value })} />
              )}
            </Field>
            <Checkbox
              label={t('workflow.parameter.required')}
              hint={t('workflow.parameter.requiredHint')}
              checked={parameter.required}
              onCheckedChange={(required) => setParameter(parameter.key, { required })}
            />
            {!parameter.required && (
              <Field label={t('workflow.parameter.default')}>
                {(props) => (
                  <Input {...props} mono maxLength={1000} value={parameter.value} onChange={(event) => setParameter(parameter.key, { value: event.target.value })} />
                )}
              </Field>
            )}
          </fieldset>
        ))}
        <Button
          disabled={values.parameters.length >= 20}
          onClick={() => form.set('parameters', [...values.parameters, parameterDraft()])}
          icon={<Plus className="size-4" aria-hidden />}
        >
          {t('workflow.parameter.add')}
        </Button>
      </FormSection>

      <FormSection title={t('workflow.steps')} description={t('workflow.stepsHint')}>
        <p role="status" className="sr-only">
          {moved}
        </p>
        {form.error('steps') && <p className="text-sm text-danger">{form.error('steps')}</p>}
        <ol ref={list} className="space-y-4">
          {values.steps.map((step, index) => (
            <li key={step.key} className="space-y-3 border-t border-line pt-3">
              <div className="flex items-center gap-1">
                <h3 className="flex-1 font-semibold">{t('workflow.step.number', { number: index + 1 })}</h3>
                <IconButton
                  data-move={`${step.key}-up`}
                  label={t('workflow.step.up', { number: index + 1 })}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  <ArrowUp className="size-4" aria-hidden />
                </IconButton>
                <IconButton
                  data-move={`${step.key}-down`}
                  label={t('workflow.step.down', { number: index + 1 })}
                  disabled={index === values.steps.length - 1}
                  onClick={() => move(index, 1)}
                >
                  <ArrowDown className="size-4" aria-hidden />
                </IconButton>
                <IconButton
                  label={t('workflow.step.remove', { number: index + 1 })}
                  disabled={values.steps.length === 1}
                  onClick={() => form.set('steps', values.steps.filter((item) => item.key !== step.key))}
                >
                  <Trash2 className="size-4" aria-hidden />
                </IconButton>
              </div>
              <Field label={t('workflow.step.name')} error={detail[`${step.key}.name`]} required>
                {(props) => <Input {...props} maxLength={80} value={step.name} onChange={(event) => setStep(step.key, { name: event.target.value })} />}
              </Field>
              <Field label={t('workflow.step.command')} error={detail[`${step.key}.command`]} required>
                {(props) => (
                  <Textarea {...props} mono rows={3} autoCapitalize="none" value={step.command} onChange={(event) => setStep(step.key, { command: event.target.value })} />
                )}
              </Field>
              <Checkbox
                label={t('workflow.step.allowFailure')}
                checked={step.continue_on_error}
                onCheckedChange={(continue_on_error) => setStep(step.key, { continue_on_error })}
              />
            </li>
          ))}
        </ol>
        <Button
          disabled={values.steps.length >= 50}
          onClick={() => form.set('steps', [...values.steps, stepDraft()])}
          icon={<Plus className="size-4" aria-hidden />}
        >
          {t('workflow.step.add')}
        </Button>
      </FormSection>

      <div className="sticky bottom-0 z-20 -mx-4 space-y-2 border-t border-line bg-canvas px-4 py-3 md:-mx-8 md:px-8">
        <FormError message={form.formError} />
        <div className="flex flex-wrap justify-end gap-2">
          <Button asChild>
            <Link to="/workflows">{t('common.cancel')}</Link>
          </Button>
          <Button type="submit" variant="primary" busy={form.pending}>
            {t(workflow ? 'common.save' : 'workflow.create')}
          </Button>
        </div>
      </div>
      {guard.dialog}
    </form>
  )
}

function ReadOnly({ workflow }: { workflow: Workflow }) {
  const { t } = useTranslation()
  return (
    <div className="max-w-3xl space-y-6">
      <KeyValueList
        items={[
          [t('server.description'), workflow.description],
          [t('nav.servers'), workflow.servers.map((server) => server.name).join(', ') || t('workflow.noServers')],
          [t('workflow.directory'), workflow.directory && <Mono>{workflow.directory}</Mono>],
          [t('workflow.timeout'), <Duration key="timeout" seconds={workflow.timeout} />],
          [
            t('workflow.parameters'),
            workflow.parameters.length > 0 && (
              <ul className="space-y-1">
                {workflow.parameters.map((parameter) => (
                  <li key={parameter.name}>
                    <Mono>{`${parameter.name} = ${parameter.pattern}`}</Mono>
                    {parameter.description && <span className="block text-ink-2">{parameter.description}</span>}
                  </li>
                ))}
              </ul>
            ),
          ],
        ]}
      />
      {workflow.steps.map((step, index) => (
        <CodeBlock key={index} code={step.command} label={`${index + 1}. ${step.name}`} wrap />
      ))}
    </div>
  )
}
