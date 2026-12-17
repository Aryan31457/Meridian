export const CP_URL =
  process.env.NEXT_PUBLIC_CONTROL_PLANE_URL ?? "http://localhost:8001";

const ADMIN_TOKEN =
  process.env.NEXT_PUBLIC_ADMIN_TOKEN ?? "meridian-dev-admin-token";

export interface AnalyticsSummary {
  total_requests: number;
  total_cost_usd: number;
  total_tokens_in: number;
  total_tokens_out: number;
  error_rate: number;
  cache_hit_rate: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  latency_p99_ms: number;
  by_provider: Array<{
    provider: string;
    requests: number;
    cost_usd: number;
    errors: number;
  }>;
}

export interface RequestTraceRow {
  request_id: string;
  trace_id: string;
  ts: string;
  provider: string;
  model: string;
  alias: string;
  end_user: string;
  status_code: number;
  cache_status: string;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  latency_ms: number;
  ttft_ms: number;
  prompt_name: string;
  prompt_version: number;
  guardrail_actions: string[];
}

export interface SchemaField {
  key: string;
  label: string;
  type: "string" | "number" | "boolean" | "password" | "select" | string;
  default?: unknown;
  placeholder?: string;
  description?: string;
  required?: boolean;
  secret?: boolean;
  options?: string[];
}

export interface PluginHealthRow {
  name: string;
  kind: string;
  version: string;
  compatible_with: string;
  description?: string;
  enabled?: boolean;
  healthy: boolean;
  config_schema?: { fields: SchemaField[] };
  config?: Record<string, unknown>;
}

export interface ConnectorTypeSchema {
  connector_type: string;
  label: string;
  category: string;
  description: string;
  uri_field?: string;
  fields: SchemaField[];
}

export interface ServiceConnectionRow {
  id: string;
  name: string;
  connector_type: string;
  category: string;
  color: string;
  tags: string[];
  enabled: boolean;
  status: string;
  runtime_active: boolean;
  summary_target: string;
  config: Record<string, unknown>;
  last_tested_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConnectionTestResult {
  ok: boolean;
  status: string;
  latency_ms: number;
  details: Record<string, unknown>;
  error: string | null;
  tested_at: string;
}

export interface ConnectionExplorePayload {
  connection: ServiceConnectionRow;
  summary: AnalyticsSummary;
  requests: RequestTraceRow[];
  spans: Array<Record<string, unknown>>;
}

export interface AuditRow {
  id: number;
  at: string;
  actor: string;
  action: string;
  target_type: string | null;
  target_id: string | null;
}

export async function apiFetch<T>(path: string, fallback: T): Promise<{ data: T; live: boolean }> {
  try {
    const res = await fetch(`${CP_URL}${path}`, {
      headers: { "X-Meridian-Admin-Token": ADMIN_TOKEN },
      cache: "no-store",
    });
    if (!res.ok) {
      return { data: fallback, live: false };
    }
    const json = (await res.json()) as T;
    return { data: json, live: true };
  } catch {
    return { data: fallback, live: false };
  }
}

export async function apiPost<T>(path: string, body: unknown): Promise<T | null> {
  try {
    const res = await fetch(`${CP_URL}${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Meridian-Admin-Token": ADMIN_TOKEN,
      },
      body: JSON.stringify(body),
    });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export async function apiRequest<T>(
  path: string,
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE" = "GET",
  body?: unknown
): Promise<{ data: T | null; ok: boolean; error?: string }> {
  try {
    const res = await fetch(`${CP_URL}${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-Meridian-Admin-Token": ADMIN_TOKEN,
      },
      cache: "no-store",
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const errJson = (await res.json()) as { detail?: string };
        if (errJson?.detail) msg = errJson.detail;
      } catch {
        // ignore JSON parse failure
      }
      return { data: null, ok: false, error: msg };
    }
    return { data: (await res.json()) as T, ok: true };
  } catch (e) {
    return { data: null, ok: false, error: e instanceof Error ? e.message : "Network error" };
  }
}
