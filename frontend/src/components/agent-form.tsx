import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate } from '@/api/queries'
import type { Agent } from '@/api/types'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'
import { Button } from './ui/button'
import { Dialog } from './ui/dialog'
import { Field, FormError } from './ui/field'
import { Input, Textarea } from './ui/input'
import { TagInput } from './ui/multi-select'
import { toast } from './ui/toast'

interface Props {
  agent?: Agent
  onClose: () => void
  onSaved: (agent: Agent) => void
}

export function AgentFormDialog({ open, ...props }: Props & { open: boolean }) {
  const { t } = useTranslation()
  return (
    <Dialog
      open={open}
      onOpenChange={props.onClose}
      title={props.agent ? t('agent.editTitle', { name: props.agent.name }) : t('agent.addTitle')}
      description={props.agent ? undefined : t('agent.addHint')}
      footer={
        <>
          <Button onClick={props.onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="agent-form" variant="primary">
            {t(props.agent ? 'common.save' : 'agent.add')}
          </Button>
        </>
      }
    >
      <AgentForm {...props} />
    </Dialog>
  )
}

function AgentForm({ agent, onClose, onSaved }: Props) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const form = useForm({
    initial: {
      name: agent?.name ?? '',
      description: agent?.description ?? '',
      allowed_networks: agent?.allowed_networks ?? [],
    },
    validate: (values) => ({ name: validators(t).required(values.name) }),
    codeFields: { name_taken: 'name' },
    onSubmit: async (body) => {
      const saved = agent
        ? await api.patch('/api/agents/{agent_id}', { path: { agent_id: agent.id }, body })
        : await api.post('/api/agents', { body })
      await invalidate(client, 'agents', 'grants', 'overview')
      toast.success(t(agent ? 'agent.saved' : 'agent.added', { name: saved.name }))
      onClose()
      onSaved(saved)
    },
  })
  return (
    <form id="agent-form" {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('agent.name')} hint={t('onboarding.access.agentHint')} error={form.error('name')} required>
        {(props) => <Input {...props} {...form.input('name')} maxLength={80} autoFocus />}
      </Field>
      <Field label={t('agent.descriptionField')} error={form.error('description')} optional>
        {(props) => <Textarea {...props} {...form.input('description')} rows={2} maxLength={1000} />}
      </Field>
      <Field label={t('agent.networks')} hint={t('agent.networksHint')} error={form.error('allowed_networks')} optional>
        {(props) => (
          <TagInput
            {...props}
            mono
            value={form.values.allowed_networks}
            onChange={(value) => form.set('allowed_networks', value)}
          />
        )}
      </Field>
    </form>
  )
}
