-- Meridian Control Plane Postgres + pgvector DDL (0001_initial)
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS orgs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email TEXT UNIQUE NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS memberships (
  org_id UUID REFERENCES orgs(id) ON DELETE CASCADE,
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('owner','admin','developer','viewer')),
  PRIMARY KEY (org_id, user_id)
);

CREATE TABLE IF NOT EXISTS projects (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  retention_days INT NOT NULL DEFAULT 30,
  store_bodies BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (org_id, name)
);

CREATE TABLE IF NOT EXISTS api_keys (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT 'default',
  prefix TEXT NOT NULL,
  key_hash BYTEA NOT NULL,
  scopes TEXT[] NOT NULL DEFAULT '{}',
  model_allowlist TEXT[],
  expires_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  last_used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_api_keys_prefix ON api_keys (prefix);

CREATE TABLE IF NOT EXISTS provider_credentials (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id UUID NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  base_url TEXT,
  encrypted_secret BYTEA NOT NULL,
  encrypted_data_key BYTEA NOT NULL,
  key_version INT NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS routing_policies (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  alias TEXT NOT NULL,
  strategy TEXT NOT NULL,
  targets JSONB NOT NULL,
  retry JSONB NOT NULL DEFAULT '{}',
  UNIQUE (project_id, alias)
);

CREATE TABLE IF NOT EXISTS budgets (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  scope_type TEXT NOT NULL CHECK (scope_type IN ('org','project','key')),
  scope_id UUID NOT NULL,
  "window" TEXT NOT NULL CHECK ("window" IN ('day','month')),
  limit_usd NUMERIC(12,4) NOT NULL,
  thresholds NUMERIC[] NOT NULL DEFAULT '{0.5,0.8,1.0}'
);

CREATE TABLE IF NOT EXISTS rate_limits (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  scope_type TEXT NOT NULL,
  scope_id UUID NOT NULL,
  rpm INT,
  tpm INT,
  max_concurrency INT,
  fail_mode TEXT NOT NULL DEFAULT 'open' CHECK (fail_mode IN ('open','closed'))
);

CREATE TABLE IF NOT EXISTS prompts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS prompt_versions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  prompt_id UUID NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
  version INT NOT NULL,
  template JSONB NOT NULL,
  variables_schema JSONB NOT NULL DEFAULT '{}',
  created_by UUID REFERENCES users(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (prompt_id, version)
);

CREATE TABLE IF NOT EXISTS prompt_deployments (
  prompt_id UUID REFERENCES prompts(id) ON DELETE CASCADE,
  environment TEXT NOT NULL,
  split JSONB NOT NULL,
  PRIMARY KEY (prompt_id, environment)
);

CREATE TABLE IF NOT EXISTS cache_policies (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL,
  route TEXT NOT NULL DEFAULT '*',
  mode TEXT NOT NULL DEFAULT 'semantic',
  ttl_seconds INT NOT NULL DEFAULT 3600,
  similarity_threshold DOUBLE PRECISION NOT NULL DEFAULT 0.92,
  UNIQUE (project_id, route)
);

CREATE TABLE IF NOT EXISTS cache_entries (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL,
  fingerprint TEXT NOT NULL,
  embedding vector(384) NOT NULL,
  response JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cache_embedding_hnsw
  ON cache_entries USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_cache_proj_fp ON cache_entries (project_id, fingerprint);

CREATE TABLE IF NOT EXISTS datasets (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL,
  name TEXT NOT NULL,
  version INT NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dataset_items (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  dataset_id UUID REFERENCES datasets(id) ON DELETE CASCADE,
  input JSONB NOT NULL,
  expected JSONB,
  rubric TEXT,
  human_label NUMERIC
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL,
  dataset_id UUID,
  target JSONB NOT NULL,
  evaluators JSONB NOT NULL,
  status TEXT NOT NULL,
  summary JSONB NOT NULL DEFAULT '{}',
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ,
  cost_usd NUMERIC(12,4) NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS eval_scores (
  run_id UUID REFERENCES eval_runs(id) ON DELETE CASCADE,
  item_id UUID,
  evaluator TEXT NOT NULL,
  score NUMERIC NOT NULL,
  detail JSONB NOT NULL DEFAULT '{}',
  PRIMARY KEY (run_id, item_id, evaluator)
);

CREATE TABLE IF NOT EXISTS guardrail_policies (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID UNIQUE NOT NULL,
  chain JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_rules (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id UUID NOT NULL,
  name TEXT NOT NULL,
  condition JSONB NOT NULL,
  channels JSONB NOT NULL,
  enabled BOOLEAN DEFAULT true
);

CREATE TABLE IF NOT EXISTS audit_log (
  id BIGSERIAL PRIMARY KEY,
  at TIMESTAMPTZ NOT NULL DEFAULT now(),
  org_id UUID,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  diff JSONB,
  request_id TEXT
);

CREATE TABLE IF NOT EXISTS plugin_module_configs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  plugin_kind TEXT NOT NULL,
  plugin_name TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT true,
  config JSONB NOT NULL DEFAULT '{}',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (plugin_kind, plugin_name)
);

CREATE TABLE IF NOT EXISTS service_connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  connector_type TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'stream',
  color TEXT NOT NULL DEFAULT '#38bdf8',
  tags TEXT[] NOT NULL DEFAULT '{}',
  enabled BOOLEAN NOT NULL DEFAULT true,
  config JSONB NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'untested',
  last_tested_at TIMESTAMPTZ,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Defense-in-depth Row-Level Security policy on tenant-owned tables
ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE tablename = 'projects' AND policyname = 'tenant_isolation') THEN
    CREATE POLICY tenant_isolation ON projects
      USING (org_id::text = current_setting('app.current_org_id', true));
  END IF;
END $$;
