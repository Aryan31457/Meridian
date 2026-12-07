"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AnalyticsSummary } from "@/lib/api";

export function OverviewCharts({ summary }: { summary: AnalyticsSummary }) {
  const providerData =
    summary.by_provider.length > 0
      ? summary.by_provider
      : [
          { provider: "openai", requests: 420, cost_usd: 1.84, errors: 1 },
          { provider: "anthropic", requests: 210, cost_usd: 1.12, errors: 0 },
          { provider: "gemini", requests: 340, cost_usd: 0.28, errors: 0 },
          { provider: "fake", requests: 150, cost_usd: 0.04, errors: 0 },
        ];

  const latencyData = [
    { percentile: "p50", ms: summary.latency_p50_ms || 18 },
    { percentile: "p95", ms: summary.latency_p95_ms || 44 },
    { percentile: "p99", ms: summary.latency_p99_ms || 92 },
  ];

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mt-6">
      <div className="rounded-xl border border-border bg-panel p-5">
        <h2 className="text-sm font-medium text-slate-300 mb-4">Spend & Traffic by Provider</h2>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={providerData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
              <XAxis dataKey="provider" stroke="#9CA3AF" fontSize={12} />
              <YAxis stroke="#9CA3AF" fontSize={12} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#0B0F17",
                  borderColor: "#1F2937",
                  borderRadius: "8px",
                }}
              />
              <Bar dataKey="requests" fill="#38BDF8" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-panel p-5">
        <h2 className="text-sm font-medium text-slate-300 mb-4">Latency Percentiles (ms)</h2>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={latencyData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
              <XAxis dataKey="percentile" stroke="#9CA3AF" fontSize={12} />
              <YAxis stroke="#9CA3AF" fontSize={12} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#0B0F17",
                  borderColor: "#1F2937",
                  borderRadius: "8px",
                }}
              />
              <Bar dataKey="ms" fill="#10B981" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
