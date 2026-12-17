"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import {
  Activity,
  Database,
  FileCode2,
  FlaskConical,
  KeyRound,
  LayoutDashboard,
  Plus,
  ShieldAlert,
  Zap,
} from "lucide-react";
import { apiRequest, type ServiceConnectionRow } from "@/lib/api";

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
  const sp = useSearchParams();
  const activeConnId = sp.get("connection_id") ?? "";
  const [connections, setConnections] = useState<ServiceConnectionRow[]>([]);

  useEffect(() => {
    let mounted = true;
    const load = async () => {
      const res = await apiRequest<ServiceConnectionRow[]>("/admin/v1/connections");
      if (mounted && res.ok && res.data) {
        setConnections(res.data);
      }
    };
    load();
    const onChanged = () => load();
    window.addEventListener("meridian:connections-changed", onChanged);
    return () => {
      mounted = false;
      window.removeEventListener("meridian:connections-changed", onChanged);
    };
  }, []);

  return (
    <aside className="w-64 shrink-0 border-r border-border bg-panel min-h-screen p-5 flex flex-col">
      <div className="mb-6 flex items-center gap-2.5">
        <div className="h-8 w-8 rounded-lg bg-sky-500/20 border border-sky-400/40 flex items-center justify-center text-sky-400 font-bold">
          M
        </div>
        <div>
          <div className="font-semibold tracking-tight text-white">Meridian</div>
          <div className="text-xs text-slate-400">LLM Control Plane</div>
        </div>
      </div>

      <nav className="space-y-1">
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

      {/* MongoDB-Compass-style Saved Connections Rail */}
      <div className="mt-6 pt-4 border-t border-border flex-1 flex flex-col min-h-0">
        <div className="flex items-center justify-between px-1 mb-2">
          <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            <Database className="h-3 w-3 text-sky-400" />
            Connections
          </span>
          <Link
            href="/settings?new=true"
            title="New Connection"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-sky-300"
          >
            <Plus className="h-3.5 w-3.5" />
          </Link>
        </div>

        <div className="space-y-1 overflow-y-auto pr-1">
          {connections.map((c) => {
            const isSelected = activeConnId === c.id;
            return (
              <Link
                key={c.id}
                href={`/settings?connection_id=${encodeURIComponent(c.id)}`}
                className={`block rounded-lg px-2.5 py-2 text-xs transition-colors border ${
                  isSelected
                    ? "bg-sky-500/15 border-sky-500/40 text-white"
                    : "border-transparent text-slate-300 hover:bg-slate-800/60 hover:text-white"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className="h-2.5 w-2.5 rounded-full shrink-0"
                      style={{ backgroundColor: c.color || "#38bdf8" }}
                    />
                    <span className="truncate font-medium">{c.name}</span>
                  </div>
                  <span
                    className={`h-1.5 w-1.5 rounded-full shrink-0 ${
                      c.status === "connected"
                        ? "bg-emerald-400"
                        : c.enabled
                          ? "bg-amber-400"
                          : "bg-slate-600"
                    }`}
                  />
                </div>
                <div className="mt-0.5 pl-4 text-[10px] font-mono text-slate-500 truncate">
                  {c.connector_type} · {c.summary_target || "configured"}
                </div>
              </Link>
            );
          })}
          {connections.length === 0 && (
            <div className="px-2 py-2 text-[11px] text-slate-500">No saved connections yet</div>
          )}
        </div>
      </div>

      <div className="pt-4 border-t border-border text-xs text-slate-500 mt-4">
        Apache-2.0 Open Source v0.1
      </div>
    </aside>
  );
}
