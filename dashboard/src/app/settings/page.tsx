import { apiFetch, type PluginHealthRow } from "@/lib/api";

const DEMO_PLUGINS: PluginHealthRow[] = [
  { name: "openai", kind: "provider", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "anthropic", kind: "provider", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "gemini", kind: "provider", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "ollama", kind: "provider", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "fake", kind: "provider", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "pii_redactor", kind: "guardrail", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "secret_scanner", kind: "guardrail", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
  { name: "prompt_injection", kind: "guardrail", version: "0.1.0", compatible_with: ">=0.1,<0.3", healthy: true },
];

export default async function SettingsPluginsPage() {
  const { data: plugins } = await apiFetch<PluginHealthRow[]>(
    "/admin/v1/plugins",
    DEMO_PLUGINS
  );

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white mb-2">Settings, Keys & Installed Plugins</h1>
      <p className="text-sm text-slate-400 mb-6">
        Plugins loaded via Python entry points (meridian.plugins) and live health checks.
      </p>

      <div className="rounded-xl border border-border bg-panel overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-900/70 text-xs uppercase text-slate-400">
            <tr>
              <th className="px-4 py-3">Plugin</th>
              <th className="px-4 py-3">Kind</th>
              <th className="px-4 py-3">Version</th>
              <th className="px-4 py-3">API Compatibility</th>
              <th className="px-4 py-3">Health</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {plugins.map((p) => (
              <tr key={`${p.kind}-${p.name}`}>
                <td className="px-4 py-3 font-mono text-sky-300">{p.name}</td>
                <td className="px-4 py-3 text-white">{p.kind}</td>
                <td className="px-4 py-3 text-slate-300">{p.version}</td>
                <td className="px-4 py-3 font-mono text-xs text-slate-400">{p.compatible_with}</td>
                <td className="px-4 py-3">
                  <span
                    className={`rounded px-2 py-0.5 text-xs ${
                      p.healthy
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "bg-rose-500/20 text-rose-300"
                    }`}
                  >
                    {p.healthy ? "healthy" : "unhealthy"}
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
