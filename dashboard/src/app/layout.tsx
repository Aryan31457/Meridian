import type { Metadata } from "next";
import { Suspense } from "react";
import "./globals.css";
import { Sidebar } from "@/components/Sidebar";

export const metadata: Metadata = {
  title: "Meridian | Open-Source LLM Control Plane",
  description: "Routing, budgets, semantic caching, guardrails, observability, and evals.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="flex min-h-screen bg-obsidian text-slate-100">
        <Suspense fallback={<aside className="w-64 shrink-0 border-r border-border bg-panel min-h-screen" />}>
          <Sidebar />
        </Suspense>
        <main className="flex-1 p-8 overflow-y-auto">{children}</main>
      </body>
    </html>
  );
}
