"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Copy,
  Database,
  Pencil,
  Plug,
  Plus,
  Power,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import {
  apiRequest,
  type ConnectorTypeSchema,
  type ConnectionTestResult,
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

export default function SettingsPluginsPage() {
  const [activeTab, setActiveTab] = useState<"connections" | "plugins">("connections");
  const [connections, setConnections] = useState<ServiceConnectionRow[]>([]);
  const [connectorTypes, setConnectorTypes] =
    useState<ConnectorTypeSchema[]>(FALLBACK_CONNECTOR_TYPES);
  const [plugins, setPlugins] = useState<PluginHealthRow[]>([]);
  const [live, setLive] = useState(true);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [loading, setLoading] = useState(true);

  // Filters
  const [connSearch, setConnSearch] = useState("");
  const [connCategory, setConnCategory] = useState("all");
  const [pluginKindFilter, setPluginKindFilter] = useState("all");
  const [pluginSearch, setPluginSearch] = useState("");

  // MongoDB-Compass-style Connection Editor Drawer/Modal
  const [editorOpen, setEditorOpen] = useState(false);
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
    }
    if (pluginsRes.ok && pluginsRes.data) {
      setPlugins(pluginsRes.data);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const activeSchema = useMemo(
    () =>
      connectorTypes.find((c) => c.connector_type === connType) ??
      connectorTypes[0] ??
      FALLBACK_CONNECTOR_TYPES[0],
    [connectorTypes, connType]
  );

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
    if (!res.ok) {
      setBanner({ kind: "err", text: res.error || "Failed to save connection." });
      return;
    }
    setEditorOpen(false);
    setBanner({
      kind: "ok",
      text: editingConnId
        ? `Updated connection "${connName.trim()}".`
        : `Saved connection "${connName.trim()}".`,
    });
    await loadAll();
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
    await loadAll();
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
    await loadAll();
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
      if (connCategory !== "all" && c.category !== connCategory) return false;
      if (!q) return true;
      return (
        c.name.toLowerCase().includes(q) ||
        c.connector_type.toLowerCase().includes(q) ||
        c.summary_target.toLowerCase().includes(q) ||
        c.tags.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [connections, connCategory, connSearch]);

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

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">
            Connections & Plugin Modules
          </h1>
          <p className="text-sm text-slate-400">
            Configure named infrastructure connections (Kafka bootstrap clusters, ClickHouse, Redis,
            OTel, providers) and modular Meridian plugins directly from the UI.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => loadAll()}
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
          Control Plane API is unreachable — displaying local connector schema definitions. Start
          Control Plane on port 8001 to persist and test live connections.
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
          Saved Connections ({connections.length})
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

      {/* SAVED CONNECTIONS TAB */}
      {activeTab === "connections" && (
        <div className="space-y-5">
          {/* MongoDB-Compass-style Add / Edit Connection Form */}
          {editorOpen && (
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

              {/* Dynamic Schema Fields */}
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
                              setConnConfig((prev) => ({ ...prev, [field.key]: e.target.checked }))
                            }
                            className="rounded border-border bg-slate-900 text-sky-500"
                          />
                          <span>Enabled</span>
                        </label>
                      ) : field.type === "select" ? (
                        <select
                          value={String(val ?? field.default ?? "")}
                          onChange={(e) =>
                            setConnConfig((prev) => ({ ...prev, [field.key]: e.target.value }))
                          }
                          className="w-full rounded-lg border border-border bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-400 focus:outline-none"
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
                          className="w-full rounded-lg border border-border bg-slate-900 px-3 py-2 font-mono text-xs text-white placeholder-slate-500 focus:border-sky-400 focus:outline-none"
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
                    className="rounded border-border bg-slate-900 text-sky-500"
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
                        : "Save Connection"}
                  </button>
                </div>
              </div>
            </form>
          )}

          {/* Filter Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {["all", "stream", "storage", "cache", "telemetry", "provider", "notifier"].map(
                (cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setConnCategory(cat)}
                    className={`rounded-lg px-2.5 py-1.5 text-xs capitalize transition-colors ${
                      connCategory === cat
                        ? "bg-sky-500/20 text-sky-300 border border-sky-500/30"
                        : "bg-panel text-slate-400 border border-border hover:text-white"
                    }`}
                  >
                    {cat}
                  </button>
                )
              )}
            </div>

            <div className="relative w-64">
              <Search className="h-3.5 w-3.5 text-slate-500 absolute left-3 top-2.5" />
              <input
                type="text"
                value={connSearch}
                onChange={(e) => setConnSearch(e.target.value)}
                placeholder="Filter connections..."
                className="w-full rounded-lg border border-border bg-panel pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-400 focus:outline-none"
              />
            </div>
          </div>

          {/* Saved Connection Cards */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {filteredConnections.map((conn) => (
              <div
                key={conn.id}
                className="rounded-xl border border-border bg-panel overflow-hidden flex"
              >
                <div className="w-1.5 shrink-0" style={{ backgroundColor: conn.color || "#38bdf8" }} />
                <div className="p-4 flex-1 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <h3 className="text-sm font-semibold text-white">{conn.name}</h3>
                        <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-mono text-sky-300">
                          {conn.connector_type}
                        </span>
                      </div>
                      <div className="mt-1 font-mono text-xs text-slate-300 break-all">
                        {conn.summary_target || "No endpoint configured"}
                      </div>
                    </div>

                    <span
                      className={`rounded-full border px-2.5 py-0.5 text-[11px] capitalize ${statusBadgeClass(
                        conn.status
                      )}`}
                    >
                      {conn.status}
                    </span>
                  </div>

                  {conn.tags.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {conn.tags.map((tag) => (
                        <span
                          key={tag}
                          className="rounded bg-slate-900 border border-border px-2 py-0.5 text-[10px] text-slate-400"
                        >
                          #{tag}
                        </span>
                      ))}
                    </div>
                  )}

                  {conn.last_error && (
                    <div className="rounded bg-rose-500/10 border border-rose-500/20 px-2.5 py-1.5 text-[11px] text-rose-300">
                      {conn.last_error}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/60">
                    <div className="text-[11px] text-slate-500">
                      {conn.last_tested_at
                        ? `Tested ${new Date(conn.last_tested_at).toLocaleString()}`
                        : "Not tested yet"}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => handleToggleConnection(conn)}
                        title={conn.enabled ? "Disable connection" : "Enable connection"}
                        className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] border ${
                          conn.enabled
                            ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                            : "border-slate-700 bg-slate-900 text-slate-400"
                        }`}
                      >
                        <Power className="h-3 w-3" />
                        {conn.enabled ? "On" : "Off"}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleTestSavedConnection(conn)}
                        disabled={testingRowId === conn.id}
                        className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-2 py-1 text-[11px] text-sky-300 hover:bg-sky-500/20"
                      >
                        <Zap className="h-3 w-3" />
                        {testingRowId === conn.id ? "..." : "Test"}
                      </button>
                      <button
                        type="button"
                        onClick={() => openEditConnection(conn, false)}
                        className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[11px] text-slate-300 hover:text-white"
                      >
                        <Pencil className="h-3 w-3" />
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => openEditConnection(conn, true)}
                        title="Duplicate connection"
                        className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[11px] text-slate-300 hover:text-white"
                      >
                        <Copy className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteConnection(conn)}
                        title="Delete connection"
                        className="inline-flex items-center gap-1 rounded border border-rose-500/30 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/10"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            ))}

            {filteredConnections.length === 0 && (
              <div className="col-span-full rounded-xl border border-dashed border-border bg-panel/50 p-8 text-center space-y-3">
                <p className="text-sm text-slate-400">
                  No saved connections match the current filter.
                </p>
                <button
                  type="button"
                  onClick={() => openNewConnection("kafka")}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-2 text-xs font-medium text-slate-950 hover:bg-sky-400"
                >
                  <Plus className="h-4 w-4" />
                  Add Kafka / Service Connection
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
                            className="rounded border-border bg-slate-900 text-sky-500"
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
