export default function EvalsPage() {
  const runs = [
    {
      id: "run-v1",
      target: "support-bot@v1 (gpt-4o-mini)",
      exact: "0.94",
      judge: "0.91",
      pearson: "0.84",
      gate: "PASS",
    },
    {
      id: "run-v2-rc",
      target: "support-bot@v2-rc (gpt-4o-mini)",
      exact: "0.71",
      judge: "0.68",
      pearson: "0.84",
      gate: "FAIL (-0.23 regression)",
    },
  ];

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white mb-2">Evaluations & CI Quality Gate</h1>
      <p className="text-sm text-slate-400 mb-6">
        Dataset runs, LLM-judge human-label calibration, 95% confidence intervals, and GitHub PR gates.
      </p>

      <div className="rounded-xl border border-border bg-panel overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-900/70 text-xs uppercase text-slate-400">
            <tr>
              <th className="px-4 py-3">Run ID</th>
              <th className="px-4 py-3">Target</th>
              <th className="px-4 py-3">Exact Match</th>
              <th className="px-4 py-3">LLM Judge</th>
              <th className="px-4 py-3">Human r</th>
              <th className="px-4 py-3">CI Gate</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {runs.map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-3 font-mono text-xs text-sky-300">{r.id}</td>
                <td className="px-4 py-3 text-white">{r.target}</td>
                <td className="px-4 py-3 text-slate-300">{r.exact}</td>
                <td className="px-4 py-3 text-slate-300">{r.judge}</td>
                <td className="px-4 py-3 text-slate-300">{r.pearson}</td>
                <td className="px-4 py-3">
                  <span
                    className={`rounded px-2 py-0.5 text-xs font-medium ${
                      r.gate === "PASS"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "bg-rose-500/20 text-rose-300"
                    }`}
                  >
                    {r.gate}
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
