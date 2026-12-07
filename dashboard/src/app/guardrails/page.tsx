import { apiFetch, type AuditRow } from "@/lib/api";

export default async function GuardrailsAuditPage() {
  const { data: audit } = await apiFetch<AuditRow[]>("/admin/v1/audit?limit=20", [
    {
      id: 1,
      at: "2026-12-07T18:00:00Z",
      actor: "seed",
      action: "guardrail_policy.upsert",
      target_type: "guardrail_policy",
      target_id: "demo-app",
    },
  ]);

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white mb-2">Guardrails & Immutable Audit Log</h1>
      <p className="text-sm text-slate-400 mb-6">
        PII redaction, secret scanning, prompt-injection heuristics, and append-only governance trail.
      </p>

      <div className="rounded-xl border border-border bg-panel overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-900/70 text-xs uppercase text-slate-400">
            <tr>
              <th className="px-4 py-3">ID</th>
              <th className="px-4 py-3">Timestamp</th>
              <th className="px-4 py-3">Actor</th>
              <th className="px-4 py-3">Action</th>
              <th className="px-4 py-3">Target</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {audit.map((a) => (
              <tr key={a.id}>
                <td className="px-4 py-3 font-mono text-xs text-slate-400">#{a.id}</td>
                <td className="px-4 py-3 text-xs text-slate-300">{a.at}</td>
                <td className="px-4 py-3 text-white">{a.actor}</td>
                <td className="px-4 py-3 font-mono text-xs text-sky-300">{a.action}</td>
                <td className="px-4 py-3 text-xs text-slate-400">
                  {a.target_type}:{a.target_id}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
