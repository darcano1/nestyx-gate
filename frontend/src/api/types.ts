import type { components } from './schema'

type Schemas = components['schemas']

export type Agent = Schemas['AgentOut']
export type Approval = Schemas['ApprovalOut']
export type AuditEntry = Schemas['AuditOut']
export type Checklist = Schemas['Checklist']
export type ClientConfig = Schemas['ClientConfig']
export type Credential = Schemas['CredentialOut']
export type Execution = Schemas['ExecutionOut']
export type Finding = Schemas['Finding']
export type Grant = Schemas['GrantOut']
export type Group = Schemas['GroupOut']
export type HostKey = Schemas['HostKey']
export type Me = Schemas['Me']
export type Overview = Schemas['Overview']
export type Policy = Schemas['PolicyOut']
export type PolicyInput = Schemas['PolicyInput']
export type Reference = Schemas['Reference']
export type Server = Schemas['ServerOut']
export type ServerInput = Schemas['ServerIn']
export type Settings = Schemas['SettingsModel']
export type TestResult = Schemas['TestResult']
export type TokenCreated = Schemas['TokenCreated']
export type Vpn = Schemas['VpnOut']
export type VpnInput = Schemas['VpnIn']
export type VpnState = Schemas['VpnStatus']['state']
export type VpnValidation = Schemas['VpnValidation']
export type Workflow = Schemas['WorkflowOut']

export type AgentToken = Schemas['TokenOut']
export type AuditCheck = Schemas['AuditCheck']
export type EffectiveAccess = Schemas['EffectiveAccess']
export type ExecutionOutput = Schemas['ExecutionOutput']
export type KillSwitchResult = Schemas['KillSwitchOut']
export type Parameter = Schemas['Parameter']
export type Step = Schemas['Step']
export type User = Schemas['UserOut']
export type WorkflowInput = Schemas['WorkflowInput']

export type Mode = Policy['mode']
export type Role = Me['role']

/**
 * `public` of a VPN is an untyped object in the schema. This is what the importer writes today;
 * every property is optional so a missing one hides a row instead of breaking the page.
 */
export interface VpnFacts {
  endpoints?: string[]
  addresses?: string[]
  networks?: string[]
  dns?: string[]
  mtu?: number
  public_key?: string
  peers?: { public_key: string; preshared_key?: boolean; keepalive?: number | null }[]
  needs_login?: boolean
  needs_key_passphrase?: boolean
  client_certificate?: { subject: string; expires_at: number } | null
  ca_certificate?: { subject: string; expires_at: number } | null
  control_channel?: string | null
}
