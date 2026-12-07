import { OverviewCharts } from "@/components/OverviewCharts";
import { apiFetch, type AnalyticsSummary } from "@/lib/api";

const FALLBACK_SUMMARY: AnalyticsSummary = {
  total_requests: 1120,
  total_cost_usd: 3.284,
  total_tokens_in: 194_200,
  total_tokens_out: 82_400,
  error_rate: 0.0009,
  cache_hit_rate: 0.342,
  latency_p50_ms: 18,
  latency_p95_ms: 44,
  latency_p99_ms: 92,
  by_provider: [],
};

export default async function OverviewPage() {
  const { data: summary, live } = await apiFetch<AnalyticsSummary>(
    "/analytics/v1/summary",
    FALLBACK_SUMMARY
  );

  const cards = [
    { label: "Total Requests", value: summary.total_requests.toLocaleString() },
    { label: "Total Spend", value: `$${summary.total_cost_usd.toFixed(4)}` },
    { label: "Cache Hit Rate", value: `${(summary.cache_hit_rate * 100).toFixed(1)}%` },
    { label: "Error Rate", value: `${(summary.error_rate * 100).toFixed(2)}%` },
    { label: "Latency p95", value: `${summary.latency_p95_ms} ms` },
    {
      label: "Total Tokens",
      value: (summary.total_tokens_in + summary.total_tokens_out).toLocaleString(),
    },
  ];

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-semibold text-white">Control Plane Overview</h1>
          <p className="text-sm text-slate-400">
            Real-time gateway spend, latency percentiles, cache savings, and provider health.
          </p>
        </div>
        <span
          className={`rounded-full px-3 py-1 text-xs font-medium border ${
            live
              ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
              : "bg-amber-500/15 text-amber-300 border-amber-500/30"
          }`}
        >
          {live ? "Live Control Plane" : "Preview Mode (Connect :8001)"}
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {cards.map((c) => (
          <div key={c.label} className="rounded-xl border border-border bg-panel p-5">
            <div className="text-xs uppercase tracking-wider text-slate-400">{c.label}</div>
            <div className="mt-2 text-2xl font-semibold text-white">{c.value}</div>
          </div>
        ))}
      </div>

      <OverviewCharts summary={summary} />
    </div>
  );
}
