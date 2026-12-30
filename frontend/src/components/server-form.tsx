import { useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Plus, Trash2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate, queries } from '@/api/queries'
import type { HostKey, Server, ServerInput } from '@/api/types'
import { useForm } from '@/lib/use-form'
import { useUnsavedGuard } from '@/lib/use-unsaved-guard'
import { validators } from '@/lib/validate'
import { CredentialDialog } from './credential-dialog'
import { HostKeyField } from './host-keys'
import { ENVIRONMENTS, useEnvironmentName } from './states'
import { Button, IconButton } from './ui/button'
import { CodeBlock } from './ui/data'
import { Field, FormError, FormSection } from './ui/field'
import { Checkbox, Input, PasswordInput, Select, Textarea } from './ui/input'
import { MultiSelect, TagInput } from './ui/multi-select'

const OTHER = '__other'

function initialValues(server?: Server) {
  return {
    alias: server?.alias ?? '',
    name: server?.name ?? '',
    description: server?.description ?? '',
    environment: server?.environment ?? 'production',
    tags: server?.tags ?? [],
    group_ids: server?.groups.map((group) => group.id) ?? [],
    host: server?.host ?? '',
    port: String(server?.port ?? 22),
    username: server?.username ?? '',
    vpn_id: server?.vpn?.id ?? '',
    platform: server?.platform ?? 'linux',
    login_shell: server?.login_shell ?? false,
    auth_kind: server?.auth_kind ?? 'key',
    credential_id: server?.credential?.id ?? '',
    password: '',
    host_keys: server?.host_keys ?? ([] as HostKey[]),
    directories: server?.directories ?? [],
    repositories: server?.repositories ?? [],
    deployment_notes: server?.deployment_notes ?? '',
  }
}

/**
 * Whether the stored password may be kept. The gateway binds it to the account, the way to the
 * server and its host keys; removing a key is fine, a key it does not know yet is not.
 */
function keepsPassword(server: Server | undefined, values: ReturnType<typeof initialValues>) {
  return (
    server?.auth_kind === 'password' &&
    server.host === values.host.trim() &&
    server.port === Number(values.port) &&
    server.username === values.username.trim() &&
    (server.vpn?.id ?? '') === values.vpn_id &&
    values.host_keys.every((key) => server.host_keys.some((known) => known.public_key === key.public_key))
  )
}

/** Creates or edits a server. `brief` leaves out what can wait, for the onboarding. */
export function ServerForm({
  server,
  brief = false,
  defaultVpn,
  onSaved,
  secondary,
}: {
  server?: Server
  brief?: boolean
  defaultVpn?: string
  onSaved: (server: Server) => void
  /** Beside the save button, e.g. a cancel link. */
  secondary?: ReactNode
}) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const environmentName = useEnvironmentName()
  const vpns = useQuery(queries.vpns())
  const groups = useQuery(queries.groups())
  const credentials = useQuery(queries.credentials())
  const [credentialMode, setCredentialMode] = useState<'generate' | 'import' | null>(null)

  const form = useForm({
    initial: { ...initialValues(server), ...(defaultVpn ? { vpn_id: defaultVpn } : {}) },
    codeFields: { password_required: 'password', name_taken: 'alias' },
    validate: (values) => {
      return {
        alias: check.alias(values.alias.trim()),
        name: check.required(values.name),
        environment: check.environment(values.environment),
        tags: check.tags(values.tags),
        host: check.required(values.host),
        port: check.number(values.port, 1, 65535),
        username: check.required(values.username),
        credential_id: values.auth_kind === 'key' && !values.credential_id ? t('server.form.chooseKey') : undefined,
        password:
          values.auth_kind === 'password' && !values.password && !keepsPassword(server, values)
            ? t(server?.auth_kind === 'password' ? 'server.form.passwordAgain' : 'validation.required')
            : undefined,
        host_keys: hostKeysValid(values) ? undefined : t('hostKey.missing'),
        directories: values.directories.map((entry) => check.path(entry.path)).find(Boolean),
        repositories: values.repositories.map((entry) => check.path(entry.path)).find(Boolean),
      }
    },
    onSubmit: async (values) => {
      const body: ServerInput = {
        ...values,
        alias: values.alias.trim(),
        host: values.host.trim(),
        username: values.username.trim(),
        port: Number(values.port),
        vpn_id: values.vpn_id || null,
        credential_id: values.auth_kind === 'key' ? values.credential_id : null,
        password: values.auth_kind === 'password' && values.password ? values.password : null,
      }
      const saved = server
        ? await api.put('/api/servers/{server_id}', { path: { server_id: server.id }, body })
        : await api.post('/api/servers', { body })
      await invalidate(client, 'servers', 'groups', 'vpns', 'credentials', 'overview')
      guard.release()
      onSaved(saved)
    },
  })
  const guard = useUnsavedGuard(form.dirty)

  /** Keys count for the address they were read from, see HostKeyField. */
  const [keysFor, setKeysFor] = useState(server ? `${server.vpn?.id ?? ''}|${server.host}|${server.port}` : '')
  const addressOf = (values: typeof form.values) => `${values.vpn_id}|${values.host.trim()}|${values.port.trim()}`
  function hostKeysValid(values: ReturnType<typeof initialValues>) {
    return values.host_keys.length > 0 && keysFor === `${values.vpn_id}|${values.host.trim()}|${values.port.trim()}`
  }

  const { values } = form
  const credential = credentials.data?.find((item) => item.id === values.credential_id)
  const customEnvironment = !ENVIRONMENTS.some((name) => name === values.environment)
  const passwordKept = keepsPassword(server, values)
  const passwordHint = passwordKept ? 'passwordStored' : server?.auth_kind === 'password' ? 'passwordAgain' : 'passwordHint'

  return (
    <form {...form.formProps}>
      <FormSection title={t('server.form.identity')} description={t('server.form.identityHint')}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t('server.alias')} hint={t('server.form.aliasHint')} error={form.error('alias')} required>
            {(props) => (
              <Input {...props} {...form.input('alias')} mono autoCapitalize="none" spellCheck={false} maxLength={63} placeholder="web-01" />
            )}
          </Field>
          <Field label={t('server.name')} error={form.error('name')} required>
            {(props) => <Input {...props} {...form.input('name')} maxLength={80} />}
          </Field>
          <Field label={t('server.environment')} error={customEnvironment ? undefined : form.error('environment')}>
            {(props) => (
              <Select
                {...props}
                value={customEnvironment ? OTHER : values.environment}
                onChange={(event) => form.set('environment', event.target.value === OTHER ? '' : event.target.value)}
              >
                {ENVIRONMENTS.map((name) => (
                  <option key={name} value={name}>
                    {environmentName(name)}
                  </option>
                ))}
                <option value={OTHER}>{t('server.form.customEnvironment')}</option>
              </Select>
            )}
          </Field>
          {customEnvironment ? (
            <Field label={t('server.form.environmentName')} error={form.error('environment')} required>
              {(props) => <Input {...props} {...form.input('environment')} autoCapitalize="none" maxLength={31} />}
            </Field>
          ) : (
            <Field label={t('server.platform')} error={form.error('platform')}>
              {(props) => (
                <Select {...props} value={values.platform} onChange={(event) => form.set('platform', event.target.value as Server['platform'])}>
                  <option value="linux">Linux</option>
                  <option value="macos">macOS</option>
                  <option value="windows">Windows</option>
                </Select>
              )}
            </Field>
          )}
        </div>
        {!brief && (
          <>
            <Field label={t('server.description')} hint={t('server.form.descriptionHint')} error={form.error('description')} optional>
              {(props) => <Textarea {...props} {...form.input('description')} rows={2} maxLength={2000} />}
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label={t('server.groups')} error={form.error('group_ids')} optional>
                {(props) => (
                  <MultiSelect
                    {...props}
                    options={groups.data ?? []}
                    value={values.group_ids}
                    onChange={(ids) => form.set('group_ids', ids)}
                    placeholder={t(groups.data?.length ? 'server.form.chooseGroups' : 'server.form.noGroups')}
                  />
                )}
              </Field>
              <Field label={t('server.tags')} hint={t('server.form.tagsHint')} error={form.error('tags')} optional>
                {(props) => <TagInput {...props} value={values.tags} onChange={(tags) => form.set('tags', tags)} />}
              </Field>
            </div>
          </>
        )}
      </FormSection>

      <FormSection title={t('server.form.address')} description={t('server.form.addressHint')}>
        <Field label={t('server.vpn')} hint={t('server.form.vpnHint')} error={form.error('vpn_id')}>
          {(props) => (
            <Select {...props} {...form.input('vpn_id')}>
              <option value="">{t('server.direct')}</option>
              {vpns.data?.map((vpn) => (
                <option key={vpn.id} value={vpn.id}>
                  {vpn.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <div className="grid grid-cols-[minmax(0,1fr)_6rem] gap-4">
          <Field label={t('server.host')} error={form.error('host')} required>
            {(props) => (
              <Input {...props} {...form.input('host')} mono autoCapitalize="none" spellCheck={false} maxLength={253} placeholder="192.0.2.10" />
            )}
          </Field>
          <Field label={t('server.port')} error={form.error('port')} required>
            {(props) => <Input {...props} {...form.input('port')} mono inputMode="numeric" maxLength={5} />}
          </Field>
        </div>
      </FormSection>

      <FormSection title={t('server.hostKeys')} description={t('hostKey.why')}>
        <HostKeyField
          address={{ host: values.host.trim(), port: Number(values.port), vpn_id: values.vpn_id || null }}
          stored={server?.host_keys}
          storedFor={server && { host: server.host, port: server.port, vpn_id: server.vpn?.id ?? null }}
          value={values.host_keys}
          onChange={(keys) => {
            form.set('host_keys', keys)
            setKeysFor(addressOf(values))
          }}
          error={form.error('host_keys')}
        />
      </FormSection>

      <FormSection title={t('server.form.signIn')} description={t('server.form.signInHint')}>
        <Field label={t('server.username')} hint={t('server.form.usernameHint')} error={form.error('username')} required>
          {(props) => (
            <Input {...props} {...form.input('username')} mono autoCapitalize="none" spellCheck={false} maxLength={100} placeholder="deploy" />
          )}
        </Field>
        <Field label={t('server.auth')}>
          {(props) => (
            <Select {...props} value={values.auth_kind} onChange={(event) => form.set('auth_kind', event.target.value as Server['auth_kind'])}>
              <option value="key">{t('server.authKind.key')}</option>
              <option value="password">{t('server.authKind.password')}</option>
            </Select>
          )}
        </Field>
        {values.auth_kind === 'key' ? (
          <>
            <Field label={t('server.credential')} error={form.error('credential_id')} required>
              {(props) => (
                <Select {...props} {...form.input('credential_id')}>
                  <option value="">{t(credentials.data?.length ? 'server.form.chooseKey' : 'server.form.noKeys')}</option>
                  {credentials.data?.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} ({item.algorithm})
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => setCredentialMode('generate')} icon={<Plus className="size-4" aria-hidden />}>
                {t('credential.generate.open')}
              </Button>
              <Button onClick={() => setCredentialMode('import')} icon={<KeyRound className="size-4" aria-hidden />}>
                {t('credential.import.open')}
              </Button>
            </div>
            {credential && (
              <div>
                <p className="mb-2 text-ink-2">{t('credential.install', { user: values.username.trim() || 'deploy' })}</p>
                <CodeBlock code={credential.public_key} label={t('credential.publicKey')} wrap />
              </div>
            )}
          </>
        ) : (
          <Field
            label={t('server.password')}
            hint={form.error('password') === t('server.form.passwordAgain') ? undefined : t(`server.form.${passwordHint}`)}
            error={form.error('password')}
            required={!passwordKept}
          >
            {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="new-password" />}
          </Field>
        )}
      </FormSection>

      {!brief && (
        <FormSection title={t('server.form.context')} description={t('server.form.contextHint')}>
          <EntryList
            label={t('server.directories')}
            add={t('server.form.addDirectory')}
            entries={values.directories}
            create={() => ({ path: '', description: '' })}
            onChange={(entries) => form.set('directories', entries)}
            error={form.error('directories')}
            fields={[
              { key: 'path', label: t('server.path'), mono: true },
              { key: 'description', label: t('server.description') },
            ]}
          />
          <EntryList
            label={t('server.repositories')}
            add={t('server.form.addRepository')}
            entries={values.repositories}
            create={() => ({ path: '', url: '', branch: '', description: '' })}
            onChange={(entries) => form.set('repositories', entries)}
            error={form.error('repositories')}
            fields={[
              { key: 'path', label: t('server.path'), mono: true },
              { key: 'url', label: t('server.url'), mono: true },
              { key: 'branch', label: t('server.branch'), mono: true },
              { key: 'description', label: t('server.description') },
            ]}
          />
          <Field label={t('server.notes')} hint={t('server.form.notesHint')} error={form.error('deployment_notes')} optional>
            {(props) => <Textarea {...props} {...form.input('deployment_notes')} rows={5} maxLength={20000} />}
          </Field>
          <Checkbox
            label={t('server.form.loginShell')}
            hint={t('server.form.loginShellHint')}
            checked={values.login_shell}
            onCheckedChange={(checked) => form.set('login_shell', checked)}
          />
        </FormSection>
      )}

      <div className="sticky bottom-0 z-10 -mx-1 border-t border-line bg-canvas px-1 py-3">
        <FormError message={form.formError} />
        <div className="flex flex-wrap items-center gap-2 [[role=alert]:not(:empty)+&]:mt-3">
          <Button type="submit" variant="primary" busy={form.pending}>
            {t(server ? 'common.save' : 'server.form.create')}
          </Button>
          {secondary}
        </div>
      </div>
      <CredentialDialog
        mode={credentialMode}
        onClose={() => setCredentialMode(null)}
        onCreated={(created) => {
          form.set('credential_id', created.id)
          setCredentialMode(null)
        }}
      />
      {guard.dialog}
    </form>
  )
}

function EntryList<T extends object>({
  label,
  add,
  entries,
  create,
  onChange,
  fields,
  error,
}: {
  label: string
  add: string
  entries: T[]
  create: () => T
  onChange: (entries: T[]) => void
  fields: { key: keyof T & string; label: string; mono?: boolean }[]
  error?: string
}) {
  const { t } = useTranslation()
  return (
    <fieldset>
      <legend className="mb-1 font-medium">
        {label} <span className="font-normal text-ink-3">({t('common.optional')})</span>
      </legend>
      <div className="space-y-3">
        {entries.map((entry, index) => (
          <div key={index} className="flex items-start gap-2 border-b border-line pb-3">
            <div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-2">
              {fields.map((field) => (
                <Input
                  key={field.key}
                  aria-label={`${label} ${index + 1}: ${field.label}`}
                  aria-invalid={error && field.key === 'path' ? true : undefined}
                  placeholder={field.label}
                  mono={field.mono}
                  value={String(entry[field.key])}
                  onChange={(event) =>
                    onChange(entries.map((other, i) => (i === index ? { ...other, [field.key]: event.target.value } : other)))
                  }
                />
              ))}
            </div>
            <IconButton
              label={t('common.removeItem', { name: `${label} ${index + 1}` })}
              onClick={() => onChange(entries.filter((_, i) => i !== index))}
            >
              <Trash2 className="size-4" aria-hidden />
            </IconButton>
          </div>
        ))}
        {error && <p className="text-sm text-danger">{error}</p>}
        <Button onClick={() => onChange([...entries, create()])} icon={<Plus className="size-4" aria-hidden />}>
          {add}
        </Button>
      </div>
    </fieldset>
  )
}
