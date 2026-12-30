import { useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { invalidate } from '@/api/queries'
import type { Finding, Vpn, VpnFacts, VpnInput, VpnValidation } from '@/api/types'
import { useAction } from '@/lib/use-action'
import { useForm } from '@/lib/use-form'
import { validators } from '@/lib/validate'
import { IconButton, Button } from './ui/button'
import { KeyValueList, Mono, Time } from './ui/data'
import { ConfirmDialog } from './ui/dialog'
import { Field, FormError } from './ui/field'
import { FileText, type TextFile } from './ui/file-text'
import { Checkbox, Input, PasswordInput, Select, Textarea } from './ui/input'
import { Notice } from './ui/notice'
import { TagInput } from './ui/multi-select'
import { Status, type Tone } from './ui/status'
import { toast } from './ui/toast'

type Kind = VpnInput['kind']
interface Source {
  kind: Kind
  text: string
  attachments: Record<string, string>
}

const detect = (text: string): Kind => (/^\s*\[Interface\]/im.test(text) ? 'wireguard' : 'openvpn')
const isProfile = (file: TextFile) => /\.(conf|ovpn)$/i.test(file.name)

const LEVEL: Record<Finding['level'], Tone> = { error: 'danger', warning: 'warn', info: 'idle' }

/** What the gateway noticed in a configuration, most severe first. */
export function FindingList({ findings }: { findings: Finding[] }) {
  const { t } = useTranslation()
  const order: Finding['level'][] = ['error', 'warning', 'info']
  return (
    <ul className="divide-y divide-line border-y border-line">
      {[...findings]
        .sort((a, b) => order.indexOf(a.level) - order.indexOf(b.level))
        .map((finding, index) => (
          <li key={index} className="flex flex-wrap gap-x-4 gap-y-0.5 py-2">
            <Status tone={LEVEL[finding.level]} className="w-24">
              {t(`vpn.finding.${finding.level}`)}
            </Status>
            <span className="min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]">
              {finding.message}
              {finding.line != null && <span className="text-ink-3"> {t('vpn.finding.line', { line: finding.line })}</span>}
            </span>
          </li>
        ))}
    </ul>
  )
}

/** The readable part of a VPN configuration. Keys and certificates' secrets never leave the gateway. */
export function VpnFactList({ facts }: { facts: VpnFacts }) {
  const { t } = useTranslation()
  const list = (values?: string[]) => (values?.length ? <Mono>{values.join(', ')}</Mono> : null)
  return (
    <KeyValueList
      items={[
        [t('vpn.endpoint'), list(facts.endpoints)],
        [t('vpn.addresses'), list(facts.addresses)],
        [t('vpn.networks'), list(facts.networks)],
        [t('vpn.dns'), list(facts.dns)],
        [t('vpn.mtu'), facts.mtu],
        [t('vpn.publicKey'), facts.public_key && <Mono copy>{facts.public_key}</Mono>],
        [
          t('vpn.peers'),
          facts.peers?.length ? (
            <ul className="space-y-1">
              {facts.peers.map((peer) => (
                <li key={peer.public_key}>
                  <Mono>{peer.public_key}</Mono>
                </li>
              ))}
            </ul>
          ) : null,
        ],
        [t('vpn.controlChannel'), facts.control_channel],
        [
          t('vpn.clientCertificate'),
          facts.client_certificate && (
            <>
              {facts.client_certificate.subject}, {t('vpn.expires')} <Time value={facts.client_certificate.expires_at} />
            </>
          ),
        ],
        [
          t('vpn.caCertificate'),
          facts.ca_certificate && (
            <>
              {facts.ca_certificate.subject}, {t('vpn.expires')} <Time value={facts.ca_certificate.expires_at} />
            </>
          ),
        ],
      ]}
    />
  )
}

/** Import in two steps: the gateway checks the file, then the details are filled in and saved. */
export function VpnImport({
  onSaved,
  secondary,
  replace,
}: {
  onSaved: (vpn: Vpn) => void
  secondary?: ReactNode
  /** Replace the configuration of this connection instead of adding one. */
  replace?: Vpn
}) {
  const { t } = useTranslation()
  const [source, setSource] = useState<Source>({ kind: replace?.kind ?? 'wireguard', text: '', attachments: {} })
  const [suggested, setSuggested] = useState('')
  const [result, setResult] = useState<VpnValidation>()
  const [failure, setFailure] = useState<string>()

  const check = useAction({
    action: (body: Source) =>
      api.post('/api/vpns/validate', { body }).catch((reason: unknown) => {
        setFailure(reason instanceof Error ? reason.message : String(reason))
        return null
      }),
    onDone: (validation) => {
      if (validation) setResult(validation)
    },
  })
  const change = (wanted: Source, checkNow = false) => {
    // A replacement must be of the same kind; the check then says what does not fit.
    const next = replace ? { ...wanted, kind: replace.kind } : wanted
    setSource(next)
    setResult(undefined)
    setFailure(undefined)
    if (checkNow) check.start(next)
  }
  const addFiles = (files: TextFile[]) => {
    const profile = files.find(isProfile) ?? (source.text ? undefined : files[0])
    const attachments = { ...source.attachments }
    for (const file of files) if (file !== profile) attachments[file.name] = file.text
    if (profile) setSuggested(profile.name.replace(/\.[^.]+$/, ''))
    const text = profile?.text ?? source.text
    if (files.length) change({ kind: profile ? detect(text) : source.kind, text, attachments }, Boolean(text))
  }

  return (
    <div className="max-w-3xl space-y-6">
      <div className="space-y-4">
        <Field label={t('vpn.import.file')} hint={t('vpn.import.fileHint')} required>
          {(props) => (
            <FileText
              {...props}
              multiple
              accept=".conf,.ovpn,.crt,.key,.pem,.txt"
              value={source.text}
              onChange={(text) => change({ ...source, text, kind: detect(text) })}
              onFiles={addFiles}
              placeholder={t('vpn.import.placeholder')}
            />
          )}
        </Field>
        {Object.keys(source.attachments).length > 0 && (
          <ul aria-label={t('vpn.import.attachments')} className="divide-y divide-line border-y border-line">
            {Object.keys(source.attachments).map((name) => (
              <li key={name} className="flex items-center justify-between gap-2">
                <Mono>{name}</Mono>
                <IconButton
                  label={t('common.removeItem', { name })}
                  onClick={() => {
                    const attachments = Object.entries(source.attachments).filter(([other]) => other !== name)
                    change({ ...source, attachments: Object.fromEntries(attachments) })
                  }}
                >
                  <X className="size-4" aria-hidden />
                </IconButton>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-end gap-3">
          <Field label={t('vpn.kind')} className="w-44">
            {(props) => (
              <Select {...props} value={source.kind} disabled={replace !== undefined} onChange={(event) => change({ ...source, kind: event.target.value as Kind })}>
                <option value="wireguard">WireGuard</option>
                <option value="openvpn">OpenVPN</option>
              </Select>
            )}
          </Field>
          <Button
            variant={result ? 'secondary' : 'primary'}
            busy={check.pending}
            disabled={!source.text.trim()}
            onClick={() => change(source, true)}
          >
            {t('vpn.import.check')}
          </Button>
          {!result && secondary}
        </div>
      </div>

      <div role="status" className="space-y-4">
        {check.pending && <p className="text-ink-2">{t('vpn.import.checking')}</p>}
        {failure && <Notice tone="danger">{failure}</Notice>}
        {result && (
          <>
            {result.ok ? (
              <Status tone="ok">{t('vpn.import.valid')}</Status>
            ) : (
              <Notice tone="danger" title={t('vpn.import.invalid')}>
                {t('vpn.import.invalidHint')}
              </Notice>
            )}
            {result.findings.length > 0 && <FindingList findings={result.findings} />}
            {result.ok && <VpnFactList facts={result.public} />}
          </>
        )}
      </div>

      {result?.ok &&
        (replace ? (
          <VpnReplacement vpn={replace} source={source} facts={result.public} onSaved={onSaved} />
        ) : (
          <VpnDetails source={source} facts={result.public} name={suggested} onSaved={onSaved} secondary={secondary} />
        ))}
    </div>
  )
}

function VpnDetails({
  source,
  facts,
  name,
  onSaved,
  secondary,
}: {
  source: Source
  facts: VpnFacts
  name: string
  onSaved: (vpn: Vpn) => void
  secondary?: ReactNode
}) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const form = useForm({
    initial: { ...lifecycleValues(), name, description: '', username: '', password: '', key_passphrase: '' },
    validate: (values) => ({
      name: check.required(values.name),
      username: facts.needs_login ? check.required(values.username) : undefined,
      password: facts.needs_login && !values.password ? t('validation.required') : undefined,
      key_passphrase: facts.needs_key_passphrase && !values.key_passphrase ? t('validation.required') : undefined,
      idle_timeout: check.number(values.idle_timeout, 30, 86_400),
    }),
    codeFields: { name_taken: 'name' },
    onSubmit: async (values) => {
      const vpn = await api.post('/api/vpns', {
        body: {
          ...source,
          name: values.name,
          description: values.description,
          username: values.username || null,
          password: values.password || null,
          key_passphrase: values.key_passphrase || null,
          dns: values.dns,
          always_on: values.always_on,
          idle_timeout: Number(values.idle_timeout),
        },
      })
      await invalidate(client, 'vpns', 'overview')
      onSaved(vpn)
    },
  })
  return (
    <form {...form.formProps} className="space-y-4 border-t border-line pt-6">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('vpn.name')} hint={t('vpn.nameHint')} error={form.error('name')} required>
          {(props) => <Input {...props} {...form.input('name')} maxLength={80} />}
        </Field>
        <Field label={t('vpn.description')} error={form.error('description')} optional>
          {(props) => <Input {...props} {...form.input('description')} maxLength={1000} />}
        </Field>
        {facts.needs_login && (
          <>
            <Field label={t('vpn.username')} error={form.error('username')} required>
              {(props) => <Input {...props} {...form.input('username')} autoCapitalize="none" spellCheck={false} />}
            </Field>
            <Field label={t('vpn.password')} error={form.error('password')} required>
              {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="new-password" />}
            </Field>
          </>
        )}
        {facts.needs_key_passphrase && (
          <Field label={t('vpn.keyPassphrase')} hint={t('vpn.keyPassphraseHint')} error={form.error('key_passphrase')} required>
            {(props) => <PasswordInput {...props} {...form.input('key_passphrase')} autoComplete="new-password" />}
          </Field>
        )}
      </div>
      <LifecycleFields
        values={form.values}
        onChange={form.merge}
        errors={{ dns: form.error('dns'), idle_timeout: form.error('idle_timeout') }}
      />
      <p className="text-ink-2">{t('vpn.import.writeOnly')}</p>
      <FormError message={form.formError} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" busy={form.pending}>
          {t('vpn.import.save')}
        </Button>
        {secondary}
      </div>
    </form>
  )
}

/** The login the new file needs, then a last question before the old configuration is erased. */
function VpnReplacement({
  vpn,
  source,
  facts,
  onSaved,
}: {
  vpn: Vpn
  source: Source
  facts: VpnFacts
  onSaved: (vpn: Vpn) => void
}) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const form = useForm({
    initial: { username: '', password: '', key_passphrase: '' },
    validate: (values) => ({
      username: facts.needs_login ? validators(t).required(values.username) : undefined,
      password: facts.needs_login && !values.password ? t('validation.required') : undefined,
      key_passphrase: facts.needs_key_passphrase && !values.key_passphrase ? t('validation.required') : undefined,
    }),
    onSubmit: () => {
      setConfirming(true)
      return Promise.resolve()
    },
  })
  const replace = async () => {
    const { username, password, key_passphrase } = form.values
    try {
      const saved = await api.put('/api/vpns/{vpn_id}/configuration', {
        path: { vpn_id: vpn.id },
        body: {
          ...source,
          username: username || null,
          password: password || null,
          key_passphrase: key_passphrase || null,
        },
      })
      await invalidate(client, 'vpns', 'servers', 'overview')
      onSaved(saved)
    } catch (error) {
      toast.error(error)
      throw error
    }
  }
  return (
    <form {...form.formProps} className="space-y-4 border-t border-line pt-6">
      {facts.needs_login && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t('vpn.username')} error={form.error('username')} required>
            {(props) => <Input {...props} {...form.input('username')} autoCapitalize="none" spellCheck={false} />}
          </Field>
          <Field label={t('vpn.password')} error={form.error('password')} required>
            {(props) => <PasswordInput {...props} {...form.input('password')} autoComplete="new-password" />}
          </Field>
        </div>
      )}
      {facts.needs_key_passphrase && (
        <Field label={t('vpn.keyPassphrase')} hint={t('vpn.keyPassphraseHint')} error={form.error('key_passphrase')} required>
          {(props) => <PasswordInput {...props} {...form.input('key_passphrase')} autoComplete="new-password" />}
        </Field>
      )}
      <p className="text-ink-2">{t('vpn.import.writeOnly')}</p>
      <FormError message={form.formError} />
      <Button type="submit" variant="danger-outline">
        {t('vpn.replace.action')}
      </Button>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('vpn.replace.confirmTitle', { name: vpn.name })}
        description={t('vpn.replace.warning')}
        action={t('vpn.replace.action')}
        onConfirm={replace}
      />
    </form>
  )
}

interface Lifecycle {
  dns: string[]
  idle_timeout: string
  always_on: boolean
}
const lifecycleValues = (vpn?: Vpn): Lifecycle => ({
  dns: vpn?.dns ?? [],
  idle_timeout: String(vpn?.idle_timeout ?? 300),
  always_on: vpn?.always_on ?? false,
})

function LifecycleFields({
  values,
  onChange,
  errors,
}: {
  values: Lifecycle
  onChange: (patch: Partial<Lifecycle>) => void
  errors: { dns?: string; idle_timeout?: string }
}) {
  const { t } = useTranslation()
  return (
    <>
      <Checkbox
        label={t('vpn.alwaysOn')}
        hint={t('vpn.alwaysOnHint')}
        checked={values.always_on}
        onCheckedChange={(checked) => onChange({ always_on: checked })}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('vpn.idleTimeout')} hint={t('vpn.idleTimeoutHint')} error={errors.idle_timeout}>
          {(props) => (
            <Input
              {...props}
              inputMode="numeric"
              disabled={values.always_on}
              value={values.idle_timeout}
              onChange={(event) => onChange({ idle_timeout: event.target.value })}
            />
          )}
        </Field>
        <Field label={t('vpn.dnsOverride')} hint={t('vpn.dnsOverrideHint')} error={errors.dns} optional>
          {(props) => <TagInput {...props} mono value={values.dns} onChange={(dns) => onChange({ dns })} />}
        </Field>
      </div>
    </>
  )
}

/** Settings around a VPN. The configuration itself is replaced as a whole, see VpnImport. */
export function VpnSettingsForm({ id, vpn, onSaved }: { id: string; vpn: Vpn; onSaved: (vpn: Vpn) => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const check = validators(t)
  const form = useForm({
    initial: { ...lifecycleValues(vpn), name: vpn.name, description: vpn.description },
    validate: (values) => ({
      name: check.required(values.name),
      idle_timeout: check.number(values.idle_timeout, 30, 86_400),
    }),
    codeFields: { name_taken: 'name' },
    onSubmit: async (values) => {
      const saved = await api.patch('/api/vpns/{vpn_id}', {
        path: { vpn_id: vpn.id },
        body: { ...values, idle_timeout: Number(values.idle_timeout) },
      })
      await invalidate(client, 'vpns', 'servers')
      onSaved(saved)
    },
  })
  return (
    <form id={id} {...form.formProps} className="space-y-4">
      <FormError message={form.formError} />
      <Field label={t('vpn.name')} error={form.error('name')} required>
        {(props) => <Input {...props} {...form.input('name')} maxLength={80} />}
      </Field>
      <Field label={t('vpn.description')} error={form.error('description')} optional>
        {(props) => <Textarea {...props} {...form.input('description')} rows={2} maxLength={1000} />}
      </Field>
      <LifecycleFields
        values={form.values}
        onChange={form.merge}
        errors={{ dns: form.error('dns'), idle_timeout: form.error('idle_timeout') }}
      />
      <p className="text-ink-2">{t('vpn.stored')}</p>
    </form>
  )
}
