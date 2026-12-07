import { apiFetch } from "@/lib/api";

interface CacheStats {
  hits: number;
  misses: number;
  exact_hits?: number;
  semantic_hits?: number;
  hit_rate: number;
  estimated_savings_usd: number;
}

export default async function CachePage() {
  const { data: stats } = await apiFetch<CacheStats>("/analytics/v1/cache", {
    hits: 384,
    misses: 736,
    exact_hits: 210,
    semantic_hits: 174,
    hit_rate: 0.3429,
    estimated_savings_usd: 1.942,
  });

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white mb-2">Semantic Cache Performance</h1>
      <p className="text-sm text-slate-400 mb-6">
        Tenant-isolated exact hash + 384-dim pgvector similarity cache with safety fingerprinting.
      </p>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">Hit Rate</div>
          <div className="mt-2 text-2xl font-semibold text-emerald-400">
            {(stats.hit_rate * 100).toFixed(1)}%
          </div>
        </div>
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">Estimated Savings</div>
          <div className="mt-2 text-2xl font-semibold text-white">
            ${stats.estimated_savings_usd.toFixed(4)}
          </div>
        </div>
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">Total Hits</div>
          <div className="mt-2 text-2xl font-semibold text-white">{stats.hits}</div>
        </div>
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">False-Hit Target</div>
          <div className="mt-2 text-2xl font-semibold text-sky-400">&lt; 2.0%</div>
        </div>
      </div>
    </div>
  );
}
