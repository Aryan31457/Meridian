"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Database, Plus } from "lucide-react";
import {
  apiFetch,
  apiRequest,
  type RequestTraceRow,
  type ServiceConnectionRow,
} from "@/lib/api";

const DEMO_TRACES: RequestTraceRow[] = [
  {
    request_id: "req-91a8b2",
    trace_id: "tr-agent-4401",
    ts: "2026-12-07T18:00:00Z",
    provider: "openai",
    model: "gpt-4o-mini",
    alias: "fast",
    end_user: "user-42",
    status_code: 200,
    cache_status: "hit",
    tokens_in: 120,
    tokens_out: 64,
    cost_usd: 0.0,
    latency_ms: 3,
    ttft_ms: 0,
    prompt_name: "support-bot",
    prompt_version: 2,
    guardrail_actions: ["pii_redactor:redact"],
  },
  {
    request_id: "req-72f01c",
    trace_id: "tr-agent-4401",
    ts: "2026-12-07T17:59:58Z",
    provider: "anthropic",
    model: "claude-3-5-sonnet-20241022",
    alias: "smart",
    end_user: "user-42",
    status_code: 200,
    cache_status: "miss",
    tokens_in: 512,
    tokens_out: 210,
    cost_usd: 0.004686,
    latency_ms: 412,
    ttft_ms: 118,
    prompt_name: "support-bot",
    prompt_version: 1,
    guardrail_actions: [],
  },
];

function TracesContent() {
  const router = useRouter();
  const sp = useSearchParams();
  const [connectionId, setConnectionId] = useState(sp.get("connection_id") ?? "");
  const [connections, setConnections] = useState<ServiceConnectionRow[]>([]);
  const [rows, setRows] = useState<RequestTraceRow[]>(DEMO_TRACES);
  const [modelFilter, setModelFilter] = useState("");

  useEffect(() => {
    setConnectionId(sp.get("connection_id") ?? "");
  }, [sp]);

  useEffect(() => {
    apiRequest<ServiceConnectionRow[]>("/admin/v1/connections").then((res) => {
      if (res.ok && res.data) {
        setConnections(res.data);
      }
    });
  }, []);

  useEffect(() => {
    const params = new URLSearchParams();
    if (modelFilter) params.set("model", modelFilter);
    if (connectionId) params.set("connection_id", connectionId);
    const q = params.toString() ? `?${params.toString()}` : "";
    apiFetch<RequestTraceRow[]>(`/analytics/v1/requests${q}`, DEMO_TRACES).then((res) => {
      if (res.live) {
        setRows(connectionId || modelFilter ? res.data : res.data.length > 0 ? res.data : DEMO_TRACES);
      }
    });
  }, [modelFilter, connectionId]);

  function selectConn(nextId: string) {
    setConnectionId(nextId);
    const nextUrl = nextId ? `/traces?connection_id=${encodeURIComponent(nextId)}` : "/traces";
    router.replace(nextUrl, { scroll: false });
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-white">Trace Explorer</h1>
          <p className="text-sm text-slate-400">
            Filter requests and Kafka-ingested telemetry by connection, model, trace ID, and guardrail actions.
          </p>
        </div>
        <input
          type="text"
          placeholder="Filter by model..."
          value={modelFilter}
          onChange={(e) => setModelFilter(e.target.value)}
          className="rounded-lg border border-border bg-panel px-3 py-2 text-sm text-white focus:outline-none focus:border-sky-400"
        />
      </div>

      {/* MongoDB-style Connection Scope Bar */}
      <div className="rounded-xl border border-border bg-panel px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-slate-400 mr-1">
            <Database className="h-3.5 w-3.5 text-sky-400" />
            Connection Scope:
          </span>
          <button
            type="button"
            onClick={() => selectConn("")}
            className={`rounded-lg px-2.5 py-1 text-xs border ${
              !connectionId
                ? "bg-sky-500/20 text-sky-300 border-sky-500/40 font-medium"
                : "bg-slate-950 text-slate-400 border-border hover:text-white"
            }`}
          >
            All Connections
          </button>
          {connections.map((c) => (
            <button
              key={c.id}
              type="button"
              onClick={() => selectConn(c.id)}
              className={`inline-flex items-center gap-2 rounded-lg px-2.5 py-1 text-xs border ${
                connectionId === c.id
                  ? "bg-sky-500/20 text-white border-sky-400/60 font-medium"
                  : "bg-slate-950 text-slate-300 border-border hover:text-white"
              }`}
            >
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: c.color || "#38bdf8" }}
              />
              <span>{c.name}</span>
              <span className="text-[10px] font-mono text-slate-500">{c.connector_type}</span>
            </button>
          ))}
        </div>

        <Link
          href={
            connectionId
              ? `/settings?connection_id=${encodeURIComponent(connectionId)}`
              : "/settings?new=true"
          }
          className="inline-flex items-center gap-1 rounded-lg border border-border bg-slate-950 px-2.5 py-1 text-[11px] text-sky-300 hover:border-sky-500/40"
        >
          <Plus className="h-3 w-3" />
          {connectionId ? "Inspect Connection" : "Add Connection"}
        </Link>
      </div>

      <div className="rounded-xl border border-border bg-panel overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-900/70 text-xs uppercase text-slate-400">
            <tr>
              <th className="px-4 py-3">Request / Trace</th>
              <th className="px-4 py-3">Provider / Model</th>
              <th className="px-4 py-3">Prompt</th>
              <th className="px-4 py-3">Tokens</th>
              <th className="px-4 py-3">Latency</th>
              <th className="px-4 py-3">Cache</th>
              <th className="px-4 py-3">Cost</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((r) => (
              <tr key={r.request_id} className="hover:bg-slate-800/40">
                <td className="px-4 py-3 font-mono text-xs text-sky-300">
                  <div>{r.request_id.slice(0, 12)}</div>
                  <div className="text-slate-500">{r.trace_id.slice(0, 12)}</div>
                </td>
                <td className="px-4 py-3">
                  <div className="text-white">{r.model}</div>
                  <div className="text-xs text-slate-400">{r.provider}</div>
                </td>
                <td className="px-4 py-3 text-slate-300">
                  {r.prompt_name ? `${r.prompt_name}@v${r.prompt_version}` : "—"}
                </td>
                <td className="px-4 py-3 text-slate-300">
                  {r.tokens_in} / {r.tokens_out}
                </td>
                <td className="px-4 py-3 text-slate-300">{r.latency_ms} ms</td>
                <td className="px-4 py-3">
                  <span
                    className={`rounded px-2 py-0.5 text-xs ${
                      r.cache_status === "hit"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "bg-slate-700/60 text-slate-300"
                    }`}
                  >
                    {r.cache_status}
                  </span>
                </td>
                <td className="px-4 py-3 font-mono text-xs text-slate-200">
                  ${Number(r.cost_usd).toFixed(5)}
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-xs text-slate-400">
                  No trace requests observed for this connection yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function TracesPage() {
  return (
    <Suspense fallback={<div className="text-sm text-slate-400">Loading traces...</div>}>
      <TracesContent />
    </Suspense>
  );
}
