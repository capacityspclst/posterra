// Studio catalog: which Studio components and templates builders may use.
// Posterra pushes the choice to Studio; Posterra's own components stay on.

import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { Alert, Badge, Button, Card, Empty, PageHeader, useLoad } from "../ui";

interface CatalogComponent {
  key: string;
  category: string;
  name: string;
  description: string;
  legacy: boolean;
  posterra: boolean;
  approved: boolean;
  visible: boolean;
}
/** What GET /api/studio/catalog returns. */
export interface CatalogData {
  components: CatalogComponent[];
  templates: { key: string; name: string; approved: boolean }[];
  providers: string[];
  in_sync: boolean;
  revision: number;
}

const CATEGORY_NAMES: Record<string, string> = {
  posterra: "Posterra",
  input_output: "Inputs and outputs",
  models_and_agents: "Models and agents",
  data_source: "Data sources",
  files_and_knowledge: "Files and knowledge",
  processing: "Processing",
  llm_operations: "Language model helpers",
  flow_controls: "Flow control",
  utilities: "Utilities",
  tools: "Tools",
};

function categoryName(c: string): string {
  return CATEGORY_NAMES[c] ?? c.replace(/_/g, " ").replace(/^\w/, (x) => x.toUpperCase());
}

/** The Studio catalog page. */
export default function Studio() {
  const { data, error, reload, loading } = useLoad(() => api.get<CatalogData>("/api/studio/catalog"));
  const [approved, setApproved] = useState<Set<string>>(new Set());
  const [templates, setTemplates] = useState<Set<string>>(new Set());
  const [showAll, setShowAll] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!data) return;
    setApproved(new Set(data.components.filter((c) => c.approved).map((c) => c.key)));
    setTemplates(new Set(data.templates.filter((t) => t.approved).map((t) => t.key)));
  }, [data]);

  const groups = useMemo(() => {
    const out = new Map<string, CatalogComponent[]>();
    for (const c of data?.components ?? []) {
      if (!showAll && !c.approved && !approved.has(c.key)) continue;
      out.set(c.category, [...(out.get(c.category) ?? []), c]);
    }
    return [...out.entries()].sort(([a], [b]) => (a === "posterra" ? -1 : b === "posterra" ? 1 : a.localeCompare(b)));
  }, [data, showAll, approved]);

  const dirty =
    !!data &&
    (data.components.some((c) => !c.posterra && c.approved !== approved.has(c.key)) ||
      data.templates.some((t) => t.approved !== templates.has(t.key)));

  const toggle = (set: Set<string>, update: (s: Set<string>) => void, key: string, on: boolean) => {
    const next = new Set(set);
    if (on) next.add(key);
    else next.delete(key);
    update(next);
  };

  const save = async () => {
    setSaving(true);
    setMessage(null);
    try {
      const r = await api.put<{ components_allowed: number; templates_allowed: number }>("/api/studio/catalog", {
        components: [...approved],
        templates: [...templates],
      });
      setMessage({ tone: "ok", text: `Saved. Builders now see ${r.components_allowed} components and ${r.templates_allowed} templates.` });
      await reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Studio catalog"
        lead="What builders can use in Studio. Components you don't approve are hidden, and agents that use them won't run. Posterra components are always on."
        actions={
          <>
            <Button onClick={() => setShowAll(!showAll)}>{showAll ? "Show approved only" : "Show all components"}</Button>
            <Button variant="primary" onClick={save} disabled={!data || (!dirty && data.in_sync) || saving}>
              {saving ? "Saving…" : data && !data.in_sync && !dirty ? "Apply catalog" : "Save"}
            </Button>
          </>
        }
      />
      <Alert>{error}</Alert>
      {loading && <p role="status" className="muted">Loading Studio catalog…</p>}
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      {data && !data.in_sync && !dirty && <Alert tone="info">Studio and the approved catalog are out of sync. Apply the catalog to update Studio.</Alert>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(260px, 1fr)", alignItems: "start" }}>
        <div className="stack">
          {data && groups.length === 0 && <Empty>No components approved.</Empty>}
          {groups.map(([category, items]) => (
            <Card key={category} title={categoryName(category)}>
              <div className="checks catalog">
                {items.map((c) => (
                  <label key={c.key} title={c.description}>
                    <input
                      type="checkbox"
                      checked={c.posterra || approved.has(c.key)}
                      disabled={c.posterra}
                      onChange={(e) => toggle(approved, setApproved, c.key, e.target.checked)}
                    />
                    <span>
                      {c.name} {c.legacy && <Badge tone="muted">Legacy</Badge>}
                    </span>
                  </label>
                ))}
              </div>
            </Card>
          ))}
        </div>
        <div className="stack">
          <Card title="Templates">
            <p className="muted small" style={{ marginTop: 0 }}>
              Shown when a builder creates a new agent.
            </p>
            <div className="checks" style={{ flexDirection: "column" }}>
              {data?.templates.map((t) => (
                <label key={t.key}>
                  <input type="checkbox" checked={templates.has(t.key)} onChange={(e) => toggle(templates, setTemplates, t.key, e.target.checked)} />
                  {t.name}
                </label>
              ))}
            </div>
          </Card>
          <Card title="Models">
            <p className="small" style={{ margin: 0 }}>
              Builders reach models only through the gateway, using the aliases on the Gateway page. Other model providers are turned off in Studio.
            </p>
          </Card>
        </div>
      </div>
    </>
  );
}
