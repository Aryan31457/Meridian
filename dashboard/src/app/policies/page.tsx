export default function PoliciesPage() {
  const routes = [
    {
      alias: "smart",
      strategy: "priority",
      targets: "anthropic:claude-3-5-sonnet -> openai:gpt-4o -> fake:fake-smart",
      breaker: "CLOSED",
    },
    {
      alias: "fast",
      strategy: "latency",
      targets: "gemini:gemini-2.0-flash -> openai:gpt-4o-mini -> fake:fake-fast",
      breaker: "CLOSED",
    },
    {
      alias: "cheap",
      strategy: "cost",
      targets: "ollama:llama3.2 -> fake:fake-cheap",
      breaker: "CLOSED",
    },
  ];

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white mb-2">Budgets, Limits & Routing</h1>
      <p className="text-sm text-slate-400 mb-6">
        Redis Lua token buckets, reserve-settle spend budgets, circuit breakers, and routing aliases.
      </p>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">Monthly Hard Cap</div>
          <div className="mt-2 text-2xl font-semibold text-white">$100.00</div>
          <div className="mt-1 text-xs text-slate-400">Soft alerts at 50%, 80%, 100%</div>
        </div>
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">Rate Limit Policy</div>
          <div className="mt-2 text-2xl font-semibold text-white">600 RPM / 500k TPM</div>
          <div className="mt-1 text-xs text-slate-400">Redis failure mode: fail-open</div>
        </div>
        <div className="rounded-xl border border-border bg-panel p-5">
          <div className="text-xs uppercase text-slate-400">Outage Resilience</div>
          <div className="mt-2 text-2xl font-semibold text-emerald-400">99.9%+</div>
          <div className="mt-1 text-xs text-slate-400">Automatic circuit breaking + fallback</div>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-panel overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-900/70 text-xs uppercase text-slate-400">
            <tr>
              <th className="px-4 py-3">Alias</th>
              <th className="px-4 py-3">Strategy</th>
              <th className="px-4 py-3">Fallback Chain</th>
              <th className="px-4 py-3">Circuit</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {routes.map((r) => (
              <tr key={r.alias}>
                <td className="px-4 py-3 font-mono text-sky-300">{r.alias}</td>
                <td className="px-4 py-3 text-white">{r.strategy}</td>
                <td className="px-4 py-3 text-slate-300 text-xs">{r.targets}</td>
                <td className="px-4 py-3">
                  <span className="rounded bg-emerald-500/20 px-2 py-0.5 text-xs text-emerald-300">
                    {r.breaker}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
