"use client";

import { useEffect, useState } from "react";
import { apiFetch, type RequestTraceRow } from "@/lib/api";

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

export default function TracesPage() {
  const [rows, setRows] = useState<RequestTraceRow[]>(DEMO_TRACES);
  const [modelFilter, setModelFilter] = useState("");

  useEffect(() => {
    const q = modelFilter ? `?model=${encodeURIComponent(modelFilter)}` : "";
    apiFetch<RequestTraceRow[]>(`/analytics/v1/requests${q}`, DEMO_TRACES).then((res) => {
      if (res.live && res.data.length > 0) setRows(res.data);
    });
  }, [modelFilter]);

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-semibold text-white">Trace Explorer</h1>
          <p className="text-sm text-slate-400">
            Filter requests by model, trace ID, user, cache status, and guardrail actions.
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
          </tbody>
        </table>
      </div>
    </div>
  );
}
