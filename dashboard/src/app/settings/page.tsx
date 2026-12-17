"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Database,
  Pencil,
  Plug,
  Plus,
  Power,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Terminal,
  Trash2,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import {
  apiRequest,
  type ConnectionExplorePayload,
  type ConnectionTestResult,
  type ConnectorTypeSchema,
  type PluginHealthRow,
  type SchemaField,
  type ServiceConnectionRow,
} from "@/lib/api";

const COLOR_SWATCHES = [
  { label: "Sky", value: "#38bdf8" },
  { label: "Emerald", value: "#10b981" },
  { label: "Amber", value: "#f59e0b" },
  { label: "Violet", value: "#a855f7" },
  { label: "Rose", value: "#f43f5e" },
  { label: "Slate", value: "#64748b" },
];

const FALLBACK_CONNECTOR_TYPES: ConnectorTypeSchema[] = [
  {
    connector_type: "kafka",
    label: "Kafka / Redpanda Bootstrap",
    category: "stream",
    description: "Event bus & telemetry ingest stream via Kafka bootstrap servers.",
    uri_field: "bootstrap_servers",
    fields: [
      {
        key: "bootstrap_servers",
        label: "Bootstrap Servers",
        type: "string",
        default: "localhost:9092",
        placeholder: "10.0.1.10:9092,10.0.1.11:9092",
        description: "Comma-separated Kafka/Redpanda broker host:port list.",
        required: true,
      },
      {
        key: "topics",
        label: "Topics",
        type: "string",
        default: "meridian.requests, meridian.spans",
        required: true,
      },
      {
        key: "group_id",
        label: "Consumer Group ID",
        type: "string",
        default: "meridian-ingest-workers",
      },
      {
        key: "security_protocol",
        label: "Security Protocol",
        type: "select",
        default: "PLAINTEXT",
        options: ["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"],
      },
      { key: "batch_size", label: "Ingest Batch Size", type: "number", default: 1000 },
    ],
  },
];

function defaultsForFields(fields: SchemaField[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    out[f.key] = f.default !== undefined ? f.default : f.type === "boolean" ? false : "";
  }
  return out;
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case "connected":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
    case "error":
      return "bg-rose-500/15 text-rose-300 border-rose-500/30";
    case "disabled":
      return "bg-slate-700/40 text-slate-400 border-slate-600/40";
    default:
      return "bg-amber-500/15 text-amber-300 border-amber-500/30";
  }
}

function SettingsContent() {
  const router = useRouter();
  const sp = useSearchParams();
  const queryConnId = sp.get("connection_id") ?? "";
  const queryNew = sp.get("new") === "true";

  const [activeTab, setActiveTab] = useState<"connections" | "plugins">("connections");
  const [connections, setConnections] = useState<ServiceConnectionRow[]>([]);
  const [connectorTypes, setConnectorTypes] =
    useState<ConnectorTypeSchema[]>(FALLBACK_CONNECTOR_TYPES);
  const [plugins, setPlugins] = useState<PluginHealthRow[]>([]);
  const [live, setLive] = useState(true);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [loading, setLoading] = useState(true);

  // Left-rail Compass selection & filters
  const [connSearch, setConnSearch] = useState("");
  const [selectedConnId, setSelectedConnId] = useState<string>(queryConnId);
  const [exploreData, setExploreData] = useState<ConnectionExplorePayload | null>(null);
  const [exploreLoading, setExploreLoading] = useState(false);
  const [exploreSubTab, setExploreSubTab] = useState<"logs" | "spans" | "config">("logs");
  const [expandedReqId, setExpandedReqId] = useState<string | null>(null);

  // Plugin filters
  const [pluginKindFilter, setPluginKindFilter] = useState("all");
  const [pluginSearch, setPluginSearch] = useState("");

  // MongoDB-Compass-style Connection Editor
  const [editorOpen, setEditorOpen] = useState(queryNew);
  const [editingConnId, setEditingConnId] = useState<string | null>(null);
  const [connName, setConnName] = useState("");
  const [connType, setConnType] = useState("kafka");
  const [connColor, setConnColor] = useState("#38bdf8");
  const [connTags, setConnTags] = useState("prod");
  const [connEnabled, setConnEnabled] = useState(true);
  const [connConfig, setConnConfig] = useState<Record<string, unknown>>({});
  const [testingDraft, setTestingDraft] = useState(false);
  const [draftTestResult, setDraftTestResult] = useState<ConnectionTestResult | null>(null);
  const [savingConn, setSavingConn] = useState(false);

  // Row-level testing / plugin editing
  const [testingRowId, setTestingRowId] = useState<string | null>(null);
  const [editingPluginKey, setEditingPluginKey] = useState<string | null>(null);
  const [pluginDraftEnabled, setPluginDraftEnabled] = useState(true);
  const [pluginDraftConfig, setPluginDraftConfig] = useState<Record<string, unknown>>({});
  const [savingPlugin, setSavingPlugin] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    const [typesRes, connsRes, pluginsRes] = await Promise.all([
      apiRequest<ConnectorTypeSchema[]>("/admin/v1/connector-types"),
      apiRequest<ServiceConnectionRow[]>("/admin/v1/connections"),
      apiRequest<PluginHealthRow[]>("/admin/v1/plugins"),
    ]);

    const anyLive = typesRes.ok || connsRes.ok || pluginsRes.ok;
    setLive(anyLive);

    if (typesRes.ok && typesRes.data?.length) {
      setConnectorTypes(typesRes.data);
    }
    if (connsRes.ok && connsRes.data) {
      setConnections(connsRes.data);
      if (!selectedConnId && !queryNew && connsRes.data.length > 0) {
        setSelectedConnId(queryConnId || connsRes.data[0].id);
      }
    }
    if (pluginsRes.ok && pluginsRes.data) {
      setPlugins(pluginsRes.data);
    }
    setLoading(false);
  }, [queryConnId, queryNew, selectedConnId]);

  const loadExplore = useCallback(async (connId: string) => {
    if (!connId) return;
    setExploreLoading(true);
    const res = await apiRequest<ConnectionExplorePayload>(
      `/admin/v1/connections/${encodeURIComponent(connId)}/explore?limit=100`
    );
    setExploreLoading(false);
    if (res.ok && res.data) {
      setExploreData(res.data);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (queryConnId) {
      setSelectedConnId(queryConnId);
      setEditorOpen(false);
      setActiveTab("connections");
    }
  }, [queryConnId]);

  useEffect(() => {
    if (queryNew) {
      const schema = connectorTypes[0] ?? FALLBACK_CONNECTOR_TYPES[0];
      setEditingConnId(null);
      setConnName("");
      setConnType(schema.connector_type);
      setConnColor("#38bdf8");
      setConnTags("");
      setConnEnabled(true);
      setConnConfig(defaultsForFields(schema.fields));
      setDraftTestResult(null);
      setEditorOpen(true);
      setActiveTab("connections");
    }
  }, [queryNew, connectorTypes]);

  useEffect(() => {
    if (selectedConnId && !editorOpen) {
      loadExplore(selectedConnId);
    }
  }, [selectedConnId, editorOpen, loadExplore]);

  const activeSchema = useMemo(
    () =>
      connectorTypes.find((c) => c.connector_type === connType) ??
      connectorTypes[0] ??
      FALLBACK_CONNECTOR_TYPES[0],
    [connectorTypes, connType]
  );

  const selectedConnection = useMemo(
    () => connections.find((c) => c.id === selectedConnId) ?? null,
    [connections, selectedConnId]
  );

  function selectConnection(conn: ServiceConnectionRow) {
    setSelectedConnId(conn.id);
    setEditorOpen(false);
    setExpandedReqId(null);
    router.replace(`/settings?connection_id=${encodeURIComponent(conn.id)}`, { scroll: false });
  }

  function openNewConnection(presetType = "kafka") {
    const schema =
      connectorTypes.find((c) => c.connector_type === presetType) ??
      connectorTypes[0] ??
      FALLBACK_CONNECTOR_TYPES[0];
    setEditingConnId(null);
    setConnName("");
    setConnType(schema.connector_type);
    setConnColor("#38bdf8");
    setConnTags("");
    setConnEnabled(true);
    setConnConfig(defaultsForFields(schema.fields));
    setDraftTestResult(null);
    setEditorOpen(true);
  }

  function openEditConnection(row: ServiceConnectionRow, duplicate = false) {
    const schema = connectorTypes.find((c) => c.connector_type === row.connector_type);
    const merged = {
      ...(schema ? defaultsForFields(schema.fields) : {}),
      ...(row.config || {}),
    };
    setEditingConnId(duplicate ? null : row.id);
    setConnName(duplicate ? `${row.name} Copy` : row.name);
    setConnType(row.connector_type);
    setConnColor(row.color || "#38bdf8");
    setConnTags((row.tags || []).join(", "));
    setConnEnabled(row.enabled);
    setConnConfig(merged);
    setDraftTestResult(null);
    setEditorOpen(true);
  }

  function handleConnectorTypeChange(nextType: string) {
    setConnType(nextType);
    const schema = connectorTypes.find((c) => c.connector_type === nextType);
    if (schema) {
      setConnConfig(defaultsForFields(schema.fields));
    }
    setDraftTestResult(null);
  }

  async function handleTestDraft() {
    setTestingDraft(true);
    setDraftTestResult(null);
    const res = await apiRequest<ConnectionTestResult>("/admin/v1/connections/test", "POST", {
      connector_type: connType,
      config: connConfig,
    });
    setTestingDraft(false);
    if (res.ok && res.data) {
      setDraftTestResult(res.data);
    } else {
      setDraftTestResult({
        ok: false,
        status: "error",
        latency_ms: 0,
        details: {},
        error: res.error || "Failed to reach Control Plane",
        tested_at: new Date().toISOString(),
      });
    }
  }

  async function handleSaveConnection(e: React.FormEvent) {
    e.preventDefault();
    if (!connName.trim()) {
      setBanner({ kind: "err", text: "Connection Name is required." });
      return;
    }
    setSavingConn(true);
    const tagsList = connTags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);

    const res = editingConnId
      ? await apiRequest<ServiceConnectionRow>(
          `/admin/v1/connections/${editingConnId}`,
          "PATCH",
          {
            name: connName.trim(),
            color: connColor,
            tags: tagsList,
            enabled: connEnabled,
            config: connConfig,
          }
        )
      : await apiRequest<ServiceConnectionRow>("/admin/v1/connections", "POST", {
          name: connName.trim(),
          connector_type: connType,
          category: activeSchema.category,
          color: connColor,
          tags: tagsList,
          enabled: connEnabled,
          config: connConfig,
        });

    setSavingConn(false);
    if (!res.ok || !res.data) {
      setBanner({ kind: "err", text: res.error || "Failed to save connection." });
      return;
    }
    const saved = res.data;
    setEditorOpen(false);
    setBanner({
      kind: "ok",
      text: editingConnId
        ? `Updated connection "${saved.name}".`
        : `Saved & connected "${saved.name}".`,
    });
    window.dispatchEvent(new Event("meridian:connections-changed"));
    await loadAll();
    selectConnection(saved);
  }

  async function handleToggleConnection(row: ServiceConnectionRow) {
    const res = await apiRequest<ServiceConnectionRow>(
      `/admin/v1/connections/${row.id}`,
      "PATCH",
      { enabled: !row.enabled }
    );
    if (!res.ok) {
      setBanner({ kind: "err", text: res.error || "Failed to toggle connection." });
      return;
    }
    setBanner({
      kind: "ok",
      text: `${row.name} ${!row.enabled ? "enabled" : "disabled"}.`,
    });
    window.dispatchEvent(new Event("meridian:connections-changed"));
    await loadAll();
    await loadExplore(row.id);
  }

  async function handleTestSavedConnection(row: ServiceConnectionRow) {
    setTestingRowId(row.id);
    const res = await apiRequest<{
      result: ConnectionTestResult;
      connection: ServiceConnectionRow | null;
    }>(`/admin/v1/connections/${row.id}/test`, "POST");
    setTestingRowId(null);
    if (!res.ok || !res.data) {
      setBanner({ kind: "err", text: res.error || "Test request failed." });
      return;
    }
    const r = res.data.result;
    setBanner({
      kind: r.ok ? "ok" : "err",
      text: r.ok
        ? `"${row.name}" reachable in ${r.latency_ms}ms.`
        : `"${row.name}" check failed: ${r.error}`,
    });
    window.dispatchEvent(new Event("meridian:connections-changed"));
    await loadAll();
    await loadExplore(row.id);
  }

  async function handleDeleteConnection(row: ServiceConnectionRow) {
    const res = await apiRequest<{ deleted: boolean }>(
      `/admin/v1/connections/${row.id}`,
      "DELETE"
    );
    if (!res.ok) {
      setBanner({ kind: "err", text: res.error || "Failed to delete connection." });
      return;
    }
    setBanner({ kind: "ok", text: `Deleted connection "${row.name}".` });
    if (selectedConnId === row.id) {
      setSelectedConnId("");
      setExploreData(null);
    }
    window.dispatchEvent(new Event("meridian:connections-changed"));
    await loadAll();
  }

  function openPluginEditor(p: PluginHealthRow) {
    const key = `${p.kind}:${p.name}`;
    if (editingPluginKey === key) {
      setEditingPluginKey(null);
      return;
    }
    const schemaFields = p.config_schema?.fields ?? [];
    const merged = {
      ...defaultsForFields(schemaFields),
      ...(p.config ?? {}),
    };
    setEditingPluginKey(key);
    setPluginDraftEnabled(p.enabled ?? true);
    setPluginDraftConfig(merged);
  }

  async function handleTogglePlugin(p: PluginHealthRow) {
    const nextEnabled = !(p.enabled ?? true);
    const res = await apiRequest<PluginHealthRow>(
      `/admin/v1/plugins/${p.kind}/${p.name}`,
      "PUT",
      {
        enabled: nextEnabled,
        config: p.config ?? {},
      }
    );
    if (!res.ok) {
      setBanner({ kind: "err", text: res.error || "Failed to update plugin." });
      return;
    }
    setBanner({
      kind: "ok",
      text: `Plugin ${p.kind}/${p.name} ${nextEnabled ? "enabled" : "disabled"}.`,
    });
    await loadAll();
  }

  async function handleSavePluginConfig(p: PluginHealthRow) {
    setSavingPlugin(true);
    const res = await apiRequest<PluginHealthRow>(
      `/admin/v1/plugins/${p.kind}/${p.name}`,
      "PUT",
      {
        enabled: pluginDraftEnabled,
        config: pluginDraftConfig,
      }
    );
    setSavingPlugin(false);
    if (!res.ok) {
      setBanner({ kind: "err", text: res.error || "Failed to save plugin configuration." });
      return;
    }
    setEditingPluginKey(null);
    setBanner({ kind: "ok", text: `Saved configuration for ${p.kind}/${p.name}.` });
    await loadAll();
  }

  const filteredConnections = useMemo(() => {
    const q = connSearch.trim().toLowerCase();
    return connections.filter((c) => {
      if (!q) return true;
      return (
        c.name.toLowerCase().includes(q) ||
        c.connector_type.toLowerCase().includes(q) ||
        c.summary_target.toLowerCase().includes(q) ||
        c.tags.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [connections, connSearch]);

  const filteredPlugins = useMemo(() => {
    const q = pluginSearch.trim().toLowerCase();
    return plugins.filter((p) => {
      if (pluginKindFilter !== "all" && p.kind !== pluginKindFilter) return false;
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        p.kind.toLowerCase().includes(q) ||
        (p.description || "").toLowerCase().includes(q)
      );
    });
  }, [plugins, pluginKindFilter, pluginSearch]);

  const pluginKinds = useMemo(
    () => ["all", ...Array.from(new Set(plugins.map((p) => p.kind)))],
    [plugins]
  );

  const activeConn = exploreData?.connection ?? selectedConnection;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">Connections & Plugin Modules</h1>
          <p className="text-sm text-slate-400">
            Select any saved Kafka, ClickHouse, Redis, or provider connection to inspect its live
            logs and metrics — or add a new connection directly from the UI.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              loadAll();
              if (selectedConnId && !editorOpen) loadExplore(selectedConnId);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-panel px-3 py-2 text-xs text-slate-300 hover:text-white"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
          <button
            type="button"
            onClick={() => {
              setActiveTab("connections");
              openNewConnection("kafka");
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-2 text-xs font-medium text-slate-950 hover:bg-sky-400"
          >
            <Plus className="h-4 w-4" />
            New Connection
          </button>
        </div>
      </div>

      {!live && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
          Control Plane API is unreachable — displaying local connector schema definitions.
        </div>
      )}

      {banner && (
        <div
          className={`flex items-center justify-between rounded-xl border px-4 py-3 text-xs ${
            banner.kind === "ok"
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
              : "border-rose-500/30 bg-rose-500/10 text-rose-200"
          }`}
        >
          <span>{banner.text}</span>
          <button type="button" onClick={() => setBanner(null)} className="opacity-70 hover:opacity-100">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Navigation Tabs */}
      <div className="flex items-center gap-2 border-b border-border pb-3">
        <button
          type="button"
          onClick={() => setActiveTab("connections")}
          className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition-colors ${
            activeTab === "connections"
              ? "bg-sky-500/15 text-sky-300 border border-sky-500/30"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <Database className="h-4 w-4" />
          Connections Workspace ({connections.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("plugins")}
          className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition-colors ${
            activeTab === "plugins"
              ? "bg-sky-500/15 text-sky-300 border border-sky-500/30"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <SlidersHorizontal className="h-4 w-4" />
          Plugin Modules ({plugins.length})
        </button>
      </div>

      {/* MONGODB-COMPASS-STYLE SPLIT PANE */}
      {activeTab === "connections" && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* LEFT PANE: Existing Connections */}
          <div className="lg:col-span-4 xl:col-span-3 rounded-xl border border-border bg-panel overflow-hidden">
            <div className="p-3.5 border-b border-border space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Saved Connections
                </span>
                <button
                  type="button"
                  onClick={() => openNewConnection("kafka")}
                  className="inline-flex items-center gap-1 rounded bg-sky-500/15 border border-sky-500/30 px-2 py-1 text-[11px] text-sky-300 hover:bg-sky-500/25"
                >
                  <Plus className="h-3 w-3" />
                  Add
                </button>
              </div>
              <div className="relative">
                <Search className="h-3.5 w-3.5 text-slate-500 absolute left-2.5 top-2" />
                <input
                  type="text"
                  value={connSearch}
                  onChange={(e) => setConnSearch(e.target.value)}
                  placeholder="Filter connections..."
                  className="w-full rounded-lg border border-border bg-slate-950 pl-8 pr-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-400 focus:outline-none"
                />
              </div>
            </div>

            <div className="divide-y divide-border/70 max-h-[680px] overflow-y-auto">
              {filteredConnections.map((conn) => {
                const isSelected = !editorOpen && selectedConnId === conn.id;
                return (
                  <button
                    key={conn.id}
                    type="button"
                    onClick={() => selectConnection(conn)}
                    className={`w-full text-left flex items-stretch transition-colors ${
                      isSelected ? "bg-sky-500/10" : "hover:bg-slate-800/40"
                    }`}
                  >
                    <div
                      className="w-1.5 shrink-0"
                      style={{ backgroundColor: conn.color || "#38bdf8" }}
                    />
                    <div className="p-3 flex-1 min-w-0 space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-white truncate">
                          {conn.name}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] capitalize shrink-0 ${statusBadgeClass(
                            conn.status
                          )}`}
                        >
                          {conn.status}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
                        <span className="font-mono truncate">
                          {conn.summary_target || "configured"}
                        </span>
                        <span className="rounded bg-slate-950 px-1.5 py-0.5 text-[10px] font-mono text-sky-300 shrink-0">
                          {conn.connector_type}
                        </span>
                      </div>
                    </div>
                  </button>
                );
              })}

              {filteredConnections.length === 0 && (
                <div className="p-6 text-center text-xs text-slate-500">
                  No matching connections.
                </div>
              )}
            </div>
          </div>

          {/* RIGHT PANE: New/Edit Form OR Selected Connection Inspector */}
          <div className="lg:col-span-8 xl:col-span-9 space-y-4">
            {editorOpen ? (
              <form
                onSubmit={handleSaveConnection}
                className="rounded-xl border border-sky-500/40 bg-panel p-5 space-y-5"
              >
                <div className="flex items-center justify-between border-b border-border pb-3">
                  <div className="flex items-center gap-2">
                    <Plug className="h-4 w-4 text-sky-400" />
                    <h2 className="text-base font-semibold text-white">
                      {editingConnId ? "Edit Saved Connection" : "New Connection"}
                    </h2>
                  </div>
                  <button
                    type="button"
                    onClick={() => setEditorOpen(false)}
                    className="text-slate-400 hover:text-white"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  <div>
                    <label className="block text-xs font-medium text-slate-300 mb-1.5">
                      Connection Name *
                    </label>
                    <input
                      type="text"
                      required
                      value={connName}
                      onChange={(e) => setConnName(e.target.value)}
                      placeholder="e.g. Prod Kafka Cluster"
                      className="w-full rounded-lg border border-border bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-400 focus:outline-none"
                    />
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-slate-300 mb-1.5">
                      Plugin / Connector Module
                    </label>
                    <select
                      value={connType}
                      disabled={Boolean(editingConnId)}
                      onChange={(e) => handleConnectorTypeChange(e.target.value)}
                      className="w-full rounded-lg border border-border bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-400 focus:outline-none disabled:opacity-60"
                    >
                      {connectorTypes.map((ct) => (
                        <option key={ct.connector_type} value={ct.connector_type}>
                          {ct.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-slate-300 mb-1.5">
                      Color Tag & Labels
                    </label>
                    <div className="flex items-center gap-2">
                      <div className="flex items-center gap-1.5">
                        {COLOR_SWATCHES.map((sw) => (
                          <button
                            key={sw.value}
                            type="button"
                            title={sw.label}
                            onClick={() => setConnColor(sw.value)}
                            className={`h-6 w-6 rounded-full border-2 transition-transform ${
                              connColor === sw.value
                                ? "border-white scale-110"
                                : "border-transparent opacity-70 hover:opacity-100"
                            }`}
                            style={{ backgroundColor: sw.value }}
                          />
                        ))}
                      </div>
                      <input
                        type="text"
                        value={connTags}
                        onChange={(e) => setConnTags(e.target.value)}
                        placeholder="prod, region-a"
                        className="flex-1 rounded-lg border border-border bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-400 focus:outline-none"
                      />
                    </div>
                  </div>
                </div>

                <p className="text-xs text-slate-400">{activeSchema.description}</p>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 rounded-lg border border-border bg-slate-950/60 p-4">
                  {activeSchema.fields.map((field) => {
                    const val = connConfig[field.key];
                    return (
                      <div key={field.key}>
                        <label className="block text-xs font-medium text-slate-300 mb-1">
                          {field.label}
                          {field.required ? " *" : ""}
                        </label>
                        {field.type === "boolean" ? (
                          <label className="inline-flex items-center gap-2 text-xs text-slate-300 pt-1">
                            <input
                              type="checkbox"
                              checked={Boolean(val)}
                              onChange={(e) =>
                                setConnConfig((prev) => ({
                                  ...prev,
                                  [field.key]: e.target.checked,
                                }))
                              }
                            />
                            <span>Enabled</span>
                          </label>
                        ) : field.type === "select" ? (
                          <select
                            value={String(val ?? field.default ?? "")}
                            onChange={(e) =>
                              setConnConfig((prev) => ({ ...prev, [field.key]: e.target.value }))
                            }
                            className="w-full rounded-lg border border-border bg-slate-900 px-3 py-2 text-xs text-white"
                          >
                            {(field.options ?? []).map((opt) => (
                              <option key={opt} value={opt}>
                                {opt}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type={
                              field.type === "password"
                                ? "password"
                                : field.type === "number"
                                  ? "number"
                                  : "text"
                            }
                            required={Boolean(field.required)}
                            value={String(val ?? "")}
                            placeholder={field.placeholder || ""}
                            onChange={(e) =>
                              setConnConfig((prev) => ({
                                ...prev,
                                [field.key]:
                                  field.type === "number" ? Number(e.target.value) : e.target.value,
                              }))
                            }
                            className="w-full rounded-lg border border-border bg-slate-900 px-3 py-2 font-mono text-xs text-white placeholder-slate-500"
                          />
                        )}
                        {field.description && (
                          <p className="mt-1 text-[11px] text-slate-500">{field.description}</p>
                        )}
                      </div>
                    );
                  })}
                </div>

                {draftTestResult && (
                  <div
                    className={`rounded-lg border p-3 text-xs space-y-1 ${
                      draftTestResult.ok
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                        : "border-rose-500/30 bg-rose-500/10 text-rose-200"
                    }`}
                  >
                    <div className="flex items-center gap-2 font-medium">
                      {draftTestResult.ok ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                      ) : (
                        <XCircle className="h-4 w-4 text-rose-400" />
                      )}
                      <span>
                        {draftTestResult.ok
                          ? `Connection verified (${draftTestResult.latency_ms}ms)`
                          : `Connection test failed: ${draftTestResult.error}`}
                      </span>
                    </div>
                    {Object.keys(draftTestResult.details || {}).length > 0 && (
                      <pre className="mt-1 overflow-x-auto text-[11px] text-slate-300 font-mono">
                        {JSON.stringify(draftTestResult.details, null, 2)}
                      </pre>
                    )}
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                  <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                    <input
                      type="checkbox"
                      checked={connEnabled}
                      onChange={(e) => setConnEnabled(e.target.checked)}
                    />
                    <span>Activate / Monitor immediately upon saving</span>
                  </label>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handleTestDraft}
                      disabled={testingDraft}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-2 text-xs text-sky-300 hover:bg-sky-500/25 disabled:opacity-60"
                    >
                      <Zap className="h-3.5 w-3.5" />
                      {testingDraft ? "Testing..." : "Test Connection"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditorOpen(false)}
                      className="rounded-lg border border-border px-3 py-2 text-xs text-slate-300 hover:text-white"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={savingConn}
                      className="rounded-lg bg-sky-500 px-4 py-2 text-xs font-medium text-slate-950 hover:bg-sky-400 disabled:opacity-60"
                    >
                      {savingConn
                        ? "Saving..."
                        : editingConnId
                          ? "Update Connection"
                          : "Save & Connect"}
                    </button>
                  </div>
                </div>
              </form>
            ) : activeConn ? (
              <>
                <div className="rounded-xl border border-border bg-panel overflow-hidden">
                  <div
                    className="h-1.5 w-full"
                    style={{ backgroundColor: activeConn.color || "#38bdf8" }}
                  />
                  <div className="p-5 space-y-4">
                    <div className="flex flex-wrap items-start justify-between gap-4">
                      <div>
                        <div className="flex items-center gap-2.5">
                          <h2 className="text-lg font-semibold text-white">{activeConn.name}</h2>
                          <span className="rounded bg-slate-950 border border-border px-2 py-0.5 text-[11px] font-mono text-sky-300">
                            {activeConn.connector_type}
                          </span>
                          <span
                            className={`rounded-full border px-2.5 py-0.5 text-[11px] capitalize ${statusBadgeClass(
                              activeConn.status
                            )}`}
                          >
                            {activeConn.status}
                          </span>
                        </div>
                        <div className="mt-1 font-mono text-xs text-slate-300">
                          {activeConn.summary_target || "No endpoint configured"}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => handleToggleConnection(activeConn)}
                          className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs ${
                            activeConn.enabled
                              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                              : "border-slate-700 bg-slate-950 text-slate-400"
                          }`}
                        >
                          <Power className="h-3.5 w-3.5" />
                          {activeConn.enabled ? "Enabled" : "Disabled"}
                        </button>
                        <button
                          type="button"
                          onClick={() => handleTestSavedConnection(activeConn)}
                          disabled={testingRowId === activeConn.id}
                          className="inline-flex items-center gap-1 rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1.5 text-xs text-sky-300 hover:bg-sky-500/20"
                        >
                          <Zap className="h-3.5 w-3.5" />
                          {testingRowId === activeConn.id ? "Testing..." : "Test"}
                        </button>
                        <button
                          type="button"
                          onClick={() => openEditConnection(activeConn, false)}
                          className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs text-slate-300 hover:text-white"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => openEditConnection(activeConn, true)}
                          title="Duplicate"
                          className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs text-slate-300 hover:text-white"
                        >
                          <Copy className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteConnection(activeConn)}
                          title="Delete"
                          className="inline-flex items-center gap-1 rounded-lg border border-rose-500/30 px-2.5 py-1.5 text-xs text-rose-300 hover:bg-rose-500/10"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {activeConn.last_error && (
                      <div className="rounded-lg bg-rose-500/10 border border-rose-500/25 px-3 py-2 text-xs text-rose-300">
                        {activeConn.last_error}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/60 text-xs">
                      <div className="flex items-center gap-4 text-slate-400">
                        <span>
                          Requests:{" "}
                          <strong className="text-white">
                            {exploreData?.summary.total_requests ?? 0}
                          </strong>
                        </span>
                        <span>
                          Error Rate:{" "}
                          <strong className="text-rose-300">
                            {((exploreData?.summary.error_rate ?? 0) * 100).toFixed(1)}%
                          </strong>
                        </span>
                        <span>
                          p95 Latency:{" "}
                          <strong className="text-sky-300">
                            {exploreData?.summary.latency_p95_ms ?? 0} ms
                          </strong>
                        </span>
                      </div>

                      <Link
                        href={`/traces?connection_id=${encodeURIComponent(activeConn.id)}`}
                        className="inline-flex items-center gap-1 rounded-lg border border-border bg-slate-950 px-2.5 py-1 text-sky-300 hover:border-sky-500/40"
                      >
                        <Activity className="h-3.5 w-3.5" />
                        Open in Trace Explorer
                        <ArrowUpRight className="h-3 w-3" />
                      </Link>
                    </div>
                  </div>
                </div>

                {/* Sub-tabs */}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    {[
                      {
                        key: "logs",
                        label: `Kafka / Request Logs (${exploreData?.requests.length ?? 0})`,
                        icon: Terminal,
                      },
                      {
                        key: "spans",
                        label: `Span Telemetry (${exploreData?.spans.length ?? 0})`,
                        icon: Activity,
                      },
                      { key: "config", label: "Connection Config", icon: SlidersHorizontal },
                    ].map(({ key, label, icon: Icon }) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => setExploreSubTab(key as "logs" | "spans" | "config")}
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs border ${
                          exploreSubTab === key
                            ? "bg-sky-500/15 text-sky-300 border-sky-500/30 font-medium"
                            : "bg-panel text-slate-400 border-border hover:text-white"
                        }`}
                      >
                        <Icon className="h-3.5 w-3.5" />
                        {label}
                      </button>
                    ))}
                  </div>

                  <button
                    type="button"
                    onClick={() => loadExplore(activeConn.id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-border bg-panel px-2.5 py-1.5 text-xs text-slate-300 hover:text-white"
                  >
                    <RefreshCw className={`h-3 w-3 ${exploreLoading ? "animate-spin" : ""}`} />
                    Reload
                  </button>
                </div>

                {exploreSubTab === "logs" && (
                  <div className="rounded-xl border border-border bg-panel overflow-hidden divide-y divide-border/70">
                    {(exploreData?.requests ?? []).map((req) => {
                      const expanded = expandedReqId === req.request_id;
                      return (
                        <div key={req.request_id} className="p-3 hover:bg-slate-800/30">
                          <button
                            type="button"
                            onClick={() => setExpandedReqId(expanded ? null : req.request_id)}
                            className="w-full text-left flex flex-wrap items-center justify-between gap-2 text-xs"
                          >
                            <div className="flex items-center gap-2">
                              {expanded ? (
                                <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                              )}
                              <span className="font-mono text-sky-300">
                                {req.request_id.slice(0, 14)}
                              </span>
                              <span className="text-white">{req.model}</span>
                              <span className="rounded bg-slate-950 border border-border px-1.5 py-0.5 text-[10px] text-slate-300">
                                {req.provider}
                              </span>
                            </div>
                            <div className="flex items-center gap-3 text-[11px] text-slate-400">
                              <span>{req.latency_ms} ms</span>
                              <span>${Number(req.cost_usd).toFixed(5)}</span>
                              <span>{req.ts}</span>
                            </div>
                          </button>
                          {expanded && (
                            <pre className="mt-2 ml-5 rounded-lg border border-border bg-slate-950 p-3 text-[11px] font-mono text-slate-300 overflow-x-auto max-h-60">
                              {JSON.stringify(req, null, 2)}
                            </pre>
                          )}
                        </div>
                      );
                    })}
                    {!exploreLoading && (exploreData?.requests ?? []).length === 0 && (
                      <div className="p-8 text-center text-xs text-slate-400">
                        No ingested events recorded for{" "}
                        <span className="font-semibold text-white">{activeConn.name}</span> yet.
                      </div>
                    )}
                  </div>
                )}

                {exploreSubTab === "spans" && (
                  <div className="rounded-xl border border-border bg-panel p-4 space-y-2">
                    {(exploreData?.spans ?? []).map((spItem, idx) => (
                      <pre
                        key={idx}
                        className="rounded-lg border border-border bg-slate-950 p-3 text-[11px] font-mono text-slate-300 overflow-x-auto"
                      >
                        {JSON.stringify(spItem, null, 2)}
                      </pre>
                    ))}
                    {(exploreData?.spans ?? []).length === 0 && (
                      <div className="py-6 text-center text-xs text-slate-400">
                        No span events observed for this connection yet.
                      </div>
                    )}
                  </div>
                )}

                {exploreSubTab === "config" && (
                  <pre className="rounded-xl border border-border bg-panel p-4 text-xs font-mono text-slate-300 overflow-x-auto">
                    {JSON.stringify(activeConn.config, null, 2)}
                  </pre>
                )}
              </>
            ) : (
              <div className="rounded-xl border border-dashed border-border bg-panel/50 p-10 text-center space-y-3">
                <p className="text-sm text-slate-400">
                  Select a saved connection on the left or create a new Kafka / infrastructure
                  connection.
                </p>
                <button
                  type="button"
                  onClick={() => openNewConnection("kafka")}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-2 text-xs font-medium text-slate-950 hover:bg-sky-400"
                >
                  <Plus className="h-4 w-4" />
                  New Connection
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* PLUGIN MODULES TAB */}
      {activeTab === "plugins" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {pluginKinds.map((kind) => (
                <button
                  key={kind}
                  type="button"
                  onClick={() => setPluginKindFilter(kind)}
                  className={`rounded-lg px-2.5 py-1.5 text-xs capitalize transition-colors ${
                    pluginKindFilter === kind
                      ? "bg-sky-500/20 text-sky-300 border border-sky-500/30"
                      : "bg-panel text-slate-400 border border-border hover:text-white"
                  }`}
                >
                  {kind}
                </button>
              ))}
            </div>

            <div className="relative w-64">
              <Search className="h-3.5 w-3.5 text-slate-500 absolute left-3 top-2.5" />
              <input
                type="text"
                value={pluginSearch}
                onChange={(e) => setPluginSearch(e.target.value)}
                placeholder="Filter plugin modules..."
                className="w-full rounded-lg border border-border bg-panel pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-400 focus:outline-none"
              />
            </div>
          </div>

          <div className="rounded-xl border border-border bg-panel overflow-hidden divide-y divide-border">
            {filteredPlugins.map((p) => {
              const key = `${p.kind}:${p.name}`;
              const isEditing = editingPluginKey === key;
              const fields = p.config_schema?.fields ?? [];
              const enabled = p.enabled ?? true;

              return (
                <div key={key} className="p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-semibold text-sky-300">
                          {p.name}
                        </span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                          {p.kind}
                        </span>
                        <span className="text-[11px] text-slate-500">v{p.version}</span>
                        <span
                          className={`rounded px-2 py-0.5 text-[11px] ${
                            !enabled
                              ? "bg-slate-700/40 text-slate-400"
                              : p.healthy
                                ? "bg-emerald-500/20 text-emerald-300"
                                : "bg-rose-500/20 text-rose-300"
                          }`}
                        >
                          {!enabled ? "disabled" : p.healthy ? "healthy" : "unhealthy"}
                        </span>
                      </div>
                      {p.description && (
                        <p className="mt-1 text-xs text-slate-400">{p.description}</p>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => handleTogglePlugin(p)}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs ${
                          enabled
                            ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                            : "border-slate-700 bg-slate-900 text-slate-400"
                        }`}
                      >
                        <Power className="h-3.5 w-3.5" />
                        {enabled ? "Enabled" : "Disabled"}
                      </button>
                      <button
                        type="button"
                        onClick={() => openPluginEditor(p)}
                        className="inline-flex items-center gap-1 rounded-lg border border-border bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200 hover:border-sky-500/40"
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5" />
                        {isEditing ? "Close" : "Configure"}
                      </button>
                    </div>
                  </div>

                  {isEditing && (
                    <div className="rounded-lg border border-sky-500/30 bg-slate-950/70 p-4 space-y-4">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium text-sky-300">
                          Module Configuration: {p.kind}/{p.name}
                        </span>
                        <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                          <input
                            type="checkbox"
                            checked={pluginDraftEnabled}
                            onChange={(e) => setPluginDraftEnabled(e.target.checked)}
                          />
                          <span>Module Active</span>
                        </label>
                      </div>

                      {fields.length > 0 ? (
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          {fields.map((field) => {
                            const val = pluginDraftConfig[field.key];
                            return (
                              <div key={field.key}>
                                <label className="block text-xs text-slate-300 mb-1">
                                  {field.label}
                                </label>
                                {field.type === "boolean" ? (
                                  <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                                    <input
                                      type="checkbox"
                                      checked={Boolean(val)}
                                      onChange={(e) =>
                                        setPluginDraftConfig((prev) => ({
                                          ...prev,
                                          [field.key]: e.target.checked,
                                        }))
                                      }
                                    />
                                    <span>Enabled</span>
                                  </label>
                                ) : field.type === "select" ? (
                                  <select
                                    value={String(val ?? field.default ?? "")}
                                    onChange={(e) =>
                                      setPluginDraftConfig((prev) => ({
                                        ...prev,
                                        [field.key]: e.target.value,
                                      }))
                                    }
                                    className="w-full rounded-lg border border-border bg-slate-900 px-3 py-1.5 text-xs text-white"
                                  >
                                    {(field.options ?? []).map((opt) => (
                                      <option key={opt} value={opt}>
                                        {opt}
                                      </option>
                                    ))}
                                  </select>
                                ) : (
                                  <input
                                    type={
                                      field.type === "password"
                                        ? "password"
                                        : field.type === "number"
                                          ? "number"
                                          : "text"
                                    }
                                    value={String(val ?? "")}
                                    placeholder={field.placeholder || ""}
                                    onChange={(e) =>
                                      setPluginDraftConfig((prev) => ({
                                        ...prev,
                                        [field.key]:
                                          field.type === "number"
                                            ? Number(e.target.value)
                                            : e.target.value,
                                      }))
                                    }
                                    className="w-full rounded-lg border border-border bg-slate-900 px-3 py-1.5 font-mono text-xs text-white"
                                  />
                                )}
                              </div>
                            );
                          })}
                        </div>
                      ) : (
                        <p className="text-xs text-slate-500">
                          This plugin module has no additional parameters; use Module Active above
                          to enable or disable it.
                        </p>
                      )}

                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setEditingPluginKey(null)}
                          className="rounded-lg border border-border px-3 py-1.5 text-xs text-slate-300"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          disabled={savingPlugin}
                          onClick={() => handleSavePluginConfig(p)}
                          className="rounded-lg bg-sky-500 px-3.5 py-1.5 text-xs font-medium text-slate-950 hover:bg-sky-400"
                        >
                          {savingPlugin ? "Saving..." : "Save Plugin Config"}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

export default function SettingsPluginsPage() {
  return (
    <Suspense fallback={<div className="text-sm text-slate-400">Loading connections...</div>}>
      <SettingsContent />
    </Suspense>
  );
}
