"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Database,
  FileCode2,
  FlaskConical,
  KeyRound,
  LayoutDashboard,
  ShieldAlert,
  Zap,
} from "lucide-react";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/traces", label: "Trace Explorer", icon: Activity },
  { href: "/prompts", label: "Prompts & A/B", icon: FileCode2 },
  { href: "/cache", label: "Semantic Cache", icon: Zap },
  { href: "/evals", label: "Evals & CI Gate", icon: FlaskConical },
  { href: "/policies", label: "Budgets & Routing", icon: Database },
  { href: "/guardrails", label: "Guardrails & Audit", icon: ShieldAlert },
  { href: "/settings", label: "Connections & Plugins", icon: KeyRound },
];

export function Sidebar() {
  const pathname = usePathname();
  return (
    <aside className="w-64 shrink-0 border-r border-border bg-panel min-h-screen p-5 flex flex-col">
      <div className="mb-8 flex items-center gap-2.5">
        <div className="h-8 w-8 rounded-lg bg-sky-500/20 border border-sky-400/40 flex items-center justify-center text-sky-400 font-bold">
          M
        </div>
        <div>
          <div className="font-semibold tracking-tight text-white">Meridian</div>
          <div className="text-xs text-slate-400">LLM Control Plane</div>
        </div>
      </div>

      <nav className="space-y-1 flex-1">
        {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
          const active = pathname === href;
          return (
            <Link
              key={href}
              href={href}
              className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors ${
                active
                  ? "bg-sky-500/15 text-sky-300 border border-sky-500/30"
                  : "text-slate-300 hover:bg-slate-800/70 hover:text-white"
              }`}
            >
              <Icon className="h-4 w-4" />
              <span>{label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="pt-4 border-t border-border text-xs text-slate-500">
        Apache-2.0 Open Source v0.1
      </div>
    </aside>
  );
}
