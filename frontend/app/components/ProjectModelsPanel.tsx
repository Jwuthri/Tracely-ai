"use client";

import { useEffect, useState } from "react";

import { fmtContext } from "@/app/lib/evaluators";

export type CatalogModel = {
  id: string;
  name: string;
  vendor: string;
  context_length?: number | null;
  prompt_per_mtok?: number | null;
  completion_per_mtok?: number | null;
  input_modalities?: string[];
  output_modalities?: string[];
};
type SearchHit = CatalogModel & { built_in: boolean; outputs_text: boolean };
type Search = { reachable: boolean; total: number; models: SearchHit[] };
type Added = CatalogModel & { in_catalog: boolean | null };
type State = { models: Added[]; key_configured: boolean; catalog_reachable: boolean };

const MODALITIES = [
  { value: "", label: "Any input" },
  { value: "image", label: "Takes images" },
  { value: "audio", label: "Takes audio" },
  { value: "video", label: "Takes video" },
  { value: "file", label: "Takes files" },
];
const FIELD =
  "rounded-lg border border-line bg-ink-900 px-3 py-2 text-[13px] text-fg focus:border-signal/50 focus:outline-none disabled:opacity-40";

function price(m: CatalogModel): string {
  const fmt = (v: number) => `$${v < 0.1 ? v.toFixed(3) : v.toFixed(2)}`;
  if (m.prompt_per_mtok == null && m.completion_per_mtok == null) return "price not listed";
  return `${m.prompt_per_mtok == null ? "–" : fmt(m.prompt_per_mtok)} / ${
    m.completion_per_mtok == null ? "–" : fmt(m.completion_per_mtok)
  } per 1M`;
}

/** One model's facts in a line: vendor, context, price, and what it takes in besides text. */
function Facts({ m }: { m: CatalogModel }) {
  const extra = (m.input_modalities ?? []).filter((x) => x !== "text");
  return (
    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-fg-faint">
      <span>{m.vendor}</span>
      {m.context_length ? <span>· {fmtContext(m.context_length)} context</span> : null}
      <span>· {price(m)}</span>
      {extra.map((x) => (
        <span key={x} className="rounded border border-line px-1.5 py-px font-mono text-[10.5px] text-fg-muted">
          {x}
        </span>
      ))}
    </div>
  );
}

/** Settings -> API keys: the workspace's own model list. Every model picker offers the built-in
 *  models plus the ones added here from OpenRouter's catalog; an added model runs on the
 *  workspace's OpenRouter key like any other. Removing one never changes a column or an audit
 *  that already runs on it. */
export function ProjectModelsPanel() {
  const [state, setState] = useState<State | null>(null);
  const [query, setQuery] = useState("");
  const [modality, setModality] = useState("");
  const [search, setSearch] = useState<Search | null>(null);
  const [searchErr, setSearchErr] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    fetch("/api/project/models", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((d: State) => setState(d))
      .catch(() => setMsg({ ok: false, text: "Could not load this workspace's models." }));
  }, []);

  // Type to filter: one request per pause in typing, not per key.
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      const qs = new URLSearchParams({ q: query, modality, limit: "50" });
      fetch(`/api/models/catalog?${qs}`, { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((d: Search) => {
          if (!live) return;
          setSearch(d);
          setSearchErr(false);
        })
        .catch(() => live && setSearchErr(true));
    }, 250);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [query, modality]);

  async function change(id: string, method: "POST" | "DELETE") {
    setBusy(id);
    setMsg(null);
    try {
      const r =
        method === "POST"
          ? await fetch("/api/project/models", {
              method,
              headers: { "content-type": "application/json" },
              body: JSON.stringify({ model_id: id }),
            })
          : await fetch(`/api/project/models/${id}`, { method });
      const d = await r.json().catch(() => null);
      if (!r.ok) {
        setMsg({ ok: false, text: d?.detail ?? `Save failed (HTTP ${r.status})` });
        return;
      }
      setState(d);
      setMsg({
        ok: true,
        text:
          method === "POST"
            ? `Added ${id}. Every model picker offers it (reload a form that is already open).`
            : `Removed ${id}.`,
      });
    } catch {
      setMsg({ ok: false, text: "Save failed: could not reach the server." });
    } finally {
      setBusy(null);
    }
  }

  const added = new Set(state?.models.map((m) => m.id) ?? []);
  const unreachable = searchErr || search?.reachable === false;

  return (
    <section className="card overflow-hidden">
      <div className="hairline px-4 py-3 text-[13px] font-semibold text-fg">Models</div>
      <div className="space-y-5 p-5">
        <p className="text-[13.5px] leading-relaxed text-fg-muted">
          Every model picker offers the built-in models: the latest from Anthropic, OpenAI, Google and
          xAI. Add any other model from OpenRouter&rsquo;s catalog here and it shows in every picker
          (evaluator columns, audits, scenarios, the assistant). It runs on this workspace&rsquo;s
          OpenRouter key.
        </p>

        {state && !state.key_configured && (
          <p className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-[12.5px] text-fg-muted">
            This workspace has no OpenRouter key yet. Added models show in the pickers but can&rsquo;t
            run until one is set:{" "}
            <a href="#openrouter-key" className="text-signal underline-offset-2 hover:underline">
              set the OpenRouter key
            </a>
            .
          </p>
        )}

        <div>
          <div className="mb-2 text-[12px] font-medium text-fg">Added to this workspace</div>
          {!state && !msg && <p className="text-[13px] text-fg-faint">Loading…</p>}
          {state && state.models.length === 0 && (
            <p className="text-[13px] text-fg-faint">No added models yet. Search the catalog below.</p>
          )}
          {state && state.models.length > 0 && (
            <ul className="divide-y divide-line/50 rounded-lg border border-line">
              {state.models.map((m) => (
                <li key={m.id} className="flex items-center justify-between gap-3 px-3 py-2.5">
                  <div className="min-w-0">
                    <div className="truncate text-[13px] text-fg">
                      {m.name} <code className="ml-1 font-mono text-[11.5px] text-fg-faint">{m.id}</code>
                    </div>
                    <Facts m={m} />
                    {m.in_catalog === false && (
                      <p className="mt-0.5 text-[11.5px] text-fail">OpenRouter no longer lists this model.</p>
                    )}
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove ${m.id}`}
                    disabled={busy !== null}
                    onClick={() => change(m.id, "DELETE")}
                    className="shrink-0 rounded-md border border-line px-2.5 py-1 text-[12px] text-fg-muted transition-colors hover:border-fail/50 hover:text-fail disabled:opacity-40"
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div>
          <div className="mb-2 text-[12px] font-medium text-fg">Search OpenRouter&rsquo;s catalog</div>
          <div className="flex flex-wrap gap-2">
            <input
              type="search"
              aria-label="Search OpenRouter models"
              placeholder="Name, id or vendor, e.g. qwen"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className={`${FIELD} min-w-0 flex-1`}
            />
            <select aria-label="Input type" value={modality} onChange={(e) => setModality(e.target.value)} className={FIELD}>
              {MODALITIES.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>

          {unreachable && (
            <p role="alert" className="mt-3 text-[12.5px] text-fail">
              OpenRouter&rsquo;s model catalog is unreachable right now, so you can&rsquo;t add models.
              Models you already added keep working.
            </p>
          )}
          {!unreachable && search && search.models.length === 0 && (
            <p className="mt-3 text-[13px] text-fg-faint">No model matches.</p>
          )}
          {!unreachable && search && search.models.length > 0 && (
            <>
              <ul className="mt-3 max-h-96 divide-y divide-line/50 overflow-y-auto rounded-lg border border-line">
                {search.models.map((m) => (
                  <li key={m.id} className="flex items-center justify-between gap-3 px-3 py-2.5">
                    <div className="min-w-0">
                      <div className="truncate text-[13px] text-fg">
                        {m.name} <code className="ml-1 font-mono text-[11.5px] text-fg-faint">{m.id}</code>
                      </div>
                      <Facts m={m} />
                    </div>
                    {m.built_in ? (
                      <span className="shrink-0 text-[12px] text-fg-faint">Built in</span>
                    ) : added.has(m.id) ? (
                      <span className="shrink-0 text-[12px] text-ok">Added</span>
                    ) : !m.outputs_text ? (
                      <span className="shrink-0 text-[12px] text-fg-faint" title="The pickers need a model that writes text">
                        No text output
                      </span>
                    ) : (
                      <button
                        type="button"
                        aria-label={`Add ${m.id}`}
                        disabled={busy !== null}
                        onClick={() => change(m.id, "POST")}
                        className="shrink-0 rounded-md border border-signal/40 bg-signal/10 px-2.5 py-1 text-[12px] text-fg transition-colors hover:bg-signal/20 disabled:opacity-40"
                      >
                        Add
                      </button>
                    )}
                  </li>
                ))}
              </ul>
              {search.total > search.models.length && (
                <p className="mt-2 text-[11.5px] text-fg-faint">
                  Showing {search.models.length} of {search.total}. Type more to narrow it down.
                </p>
              )}
            </>
          )}
        </div>

        {msg && (
          <p role={msg.ok ? "status" : "alert"} className={`text-[12.5px] ${msg.ok ? "text-ok" : "text-fail"}`}>
            {msg.text}
          </p>
        )}
      </div>
    </section>
  );
}
