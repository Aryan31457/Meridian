import { apiFetch } from "@/lib/api";

interface PromptRecord {
  id: string;
  name: string;
  versions: Array<{ version: number; template: unknown[] }>;
  deployments: Array<{ environment: string; split: Array<{ version: number; percentage: number }> }>;
}

const DEMO_PROMPTS: PromptRecord[] = [
  {
    id: "p-1",
    name: "support-bot",
    versions: [{ version: 1, template: [] }, { version: 2, template: [] }],
    deployments: [
      {
        environment: "prod",
        split: [
          { version: 1, percentage: 80 },
          { version: 2, percentage: 20 },
        ],
      },
    ],
  },
];

export default async function PromptsPage() {
  const { data: prompts } = await apiFetch<PromptRecord[]>(
    "/admin/v1/prompts?project_id=demo",
    DEMO_PROMPTS
  );

  return (
    <div>
      <h1 className="text-2xl font-semibold text-white mb-2">Prompt Registry & A/B Splits</h1>
      <p className="text-sm text-slate-400 mb-6">
        Immutable prompt versions, environment promotions (dev/staging/prod), and sticky A/B splits.
      </p>

      <div className="space-y-4">
        {prompts.map((p) => (
          <div key={p.id} className="rounded-xl border border-border bg-panel p-5">
            <div className="flex items-center justify-between">
              <div className="text-lg font-medium text-white">{p.name}</div>
              <div className="text-xs text-slate-400">{p.versions.length} immutable versions</div>
            </div>
            <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-3">
              {p.deployments.map((d) => (
                <div
                  key={d.environment}
                  className="rounded-lg border border-border bg-obsidian p-3 text-sm"
                >
                  <div className="text-xs uppercase text-sky-400 font-semibold">
                    {d.environment}
                  </div>
                  <div className="mt-1 text-slate-300">
                    {d.split.map((s) => `v${s.version}: ${s.percentage}%`).join(" | ")}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
