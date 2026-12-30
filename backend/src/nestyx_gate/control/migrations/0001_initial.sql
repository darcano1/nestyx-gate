CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
) STRICT;

CREATE TABLE users (
  id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin', 'operator', 'viewer')),
  disabled INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  last_login_at REAL
) STRICT;

CREATE TABLE web_sessions (
  id_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf TEXT NOT NULL,
  created_at REAL NOT NULL,
  last_seen_at REAL NOT NULL,
  confirmed_at REAL NOT NULL,
  ip TEXT NOT NULL,
  user_agent TEXT NOT NULL
) STRICT;

CREATE TABLE credentials (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  secret_id TEXT NOT NULL,
  algorithm TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  public_key TEXT NOT NULL,
  generated INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
) STRICT;

CREATE TABLE vpns (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL CHECK (kind IN ('wireguard', 'openvpn')),
  secret_id TEXT NOT NULL,
  public TEXT NOT NULL,
  findings TEXT NOT NULL DEFAULT '[]',
  dns TEXT NOT NULL DEFAULT '[]',
  idle_timeout INTEGER NOT NULL DEFAULT 300,
  always_on INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
) STRICT;

CREATE TABLE groups (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL
) STRICT;

CREATE TABLE servers (
  id TEXT PRIMARY KEY,
  alias TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  environment TEXT NOT NULL DEFAULT 'other',
  tags TEXT NOT NULL DEFAULT '[]',
  host TEXT NOT NULL,
  port INTEGER NOT NULL DEFAULT 22,
  username TEXT NOT NULL,
  platform TEXT NOT NULL CHECK (platform IN ('linux', 'macos', 'windows')),
  login_shell INTEGER NOT NULL DEFAULT 0,
  auth_kind TEXT NOT NULL CHECK (auth_kind IN ('key', 'password')),
  credential_id TEXT REFERENCES credentials(id) ON DELETE RESTRICT,
  password_secret_id TEXT,
  vpn_id TEXT REFERENCES vpns(id) ON DELETE RESTRICT,
  host_keys TEXT NOT NULL DEFAULT '[]',
  directories TEXT NOT NULL DEFAULT '[]',
  repositories TEXT NOT NULL DEFAULT '[]',
  deployment_notes TEXT NOT NULL DEFAULT '',
  last_test TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  CHECK ((auth_kind = 'key') = (credential_id IS NOT NULL)),
  CHECK ((auth_kind = 'password') = (password_secret_id IS NOT NULL))
) STRICT;

CREATE TABLE server_groups (
  server_id TEXT NOT NULL REFERENCES servers(id) ON DELETE CASCADE,
  group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
  PRIMARY KEY (server_id, group_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE agents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '',
  disabled INTEGER NOT NULL DEFAULT 0,
  allowed_networks TEXT NOT NULL DEFAULT '[]',
  created_at REAL NOT NULL,
  last_seen_at REAL
) STRICT;

CREATE TABLE agent_tokens (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  hash TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  revoked_at REAL,
  last_used_at REAL,
  last_ip TEXT
) STRICT;

CREATE TABLE policies (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL CHECK (mode IN ('read_only', 'restricted', 'workflows', 'full')),
  rules TEXT NOT NULL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
) STRICT;

CREATE TABLE grants (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  server_id TEXT REFERENCES servers(id) ON DELETE CASCADE,
  group_id TEXT REFERENCES groups(id) ON DELETE CASCADE,
  policy_id TEXT NOT NULL REFERENCES policies(id) ON DELETE RESTRICT,
  expires_at REAL,
  created_at REAL NOT NULL,
  CHECK ((server_id IS NULL) <> (group_id IS NULL)),
  UNIQUE (agent_id, server_id),
  UNIQUE (agent_id, group_id)
) STRICT;

CREATE TABLE workflows (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '',
  directory TEXT,
  parameters TEXT NOT NULL DEFAULT '[]',
  steps TEXT NOT NULL,
  timeout INTEGER NOT NULL DEFAULT 1800,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
) STRICT;

CREATE TABLE workflow_servers (
  workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  server_id TEXT NOT NULL REFERENCES servers(id) ON DELETE CASCADE,
  PRIMARY KEY (workflow_id, server_id)
) STRICT, WITHOUT ROWID;

-- Commands, jobs, workflow runs and sessions. Names are copied so that history
-- stays readable after an agent or server is deleted.
CREATE TABLE executions (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('command', 'diagnostic', 'job', 'workflow', 'session')),
  agent_id TEXT NOT NULL,
  agent_name TEXT NOT NULL,
  server_id TEXT NOT NULL,
  server_alias TEXT NOT NULL,
  workflow_id TEXT,
  title TEXT NOT NULL,
  command TEXT NOT NULL,
  state TEXT NOT NULL,
  reason TEXT,
  exit_code INTEGER,
  -- Set before the executor is asked to stop the work, so the request is not lost.
  stop_requested TEXT,
  timeout INTEGER NOT NULL,
  started_at REAL NOT NULL,
  finished_at REAL
) STRICT;
CREATE INDEX executions_started ON executions (started_at DESC);
CREATE INDEX executions_state ON executions (state) WHERE state = 'running';

CREATE TABLE approvals (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  server_id TEXT NOT NULL REFERENCES servers(id) ON DELETE CASCADE,
  operation TEXT NOT NULL,
  summary TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'denied', 'used', 'expired')),
  reason TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  decided_by TEXT,
  decided_at REAL
) STRICT;
CREATE INDEX approvals_state ON approvals (state, created_at DESC);

CREATE TABLE tickets (
  id_hash TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  -- The link is worth no more than the token it was requested with.
  token_id TEXT NOT NULL REFERENCES agent_tokens(id) ON DELETE CASCADE,
  -- Server and policy at that time; a change voids the link.
  access_hash TEXT NOT NULL,
  server_id TEXT NOT NULL REFERENCES servers(id) ON DELETE CASCADE,
  direction TEXT NOT NULL CHECK (direction IN ('upload', 'download')),
  path TEXT NOT NULL,
  directory INTEGER NOT NULL,
  max_bytes INTEGER NOT NULL,
  -- What an upload has to contain, if the agent said so or an approval depends on it.
  sha256 TEXT,
  mode INTEGER,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  used_at REAL
) STRICT;

CREATE TABLE audit (
  seq INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  actor_type TEXT NOT NULL,
  actor_id TEXT,
  actor_name TEXT NOT NULL,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  target_name TEXT,
  outcome TEXT NOT NULL,
  ip TEXT,
  detail TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
) STRICT;
CREATE INDEX audit_ts ON audit (ts DESC);
CREATE INDEX audit_actor ON audit (actor_id, seq DESC);
CREATE INDEX audit_target ON audit (target_id, seq DESC);
