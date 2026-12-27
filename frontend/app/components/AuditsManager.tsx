"use client";

import { AuditSafety } from "./AuditSafety";
import { AuditIntelligence, type AuditReport } from "./AuditIntelligence";
import clsx from "clsx";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState } from "react";
import type { AgentRow } from "@/app/lib/api";
import {
  formatRate,
  type Audit,
  type AuditCatalog,
  type AuditPreset,
  type TargetTool,
} from "@/app/lib/audits";
import { listJudgeModels, type JudgeModelOption } from "@/app/lib/evaluators";
import { AuditOptions, AuditRoles, DEFAULT_OPTIONS, FIELD, ModelPicker, Role, configOf, type AuditOptionsValue } from "./AuditOptions";
import { targetOptionsOf } from "./AuditOptions";
import { AuditAdvancedOptions, toolModeOf } from "./AuditAdvancedOptions";
import { PageHeader } from "./PageHeader";
import { IconChevron } from "./icons";


export function AuditsManager({
  report,
  initial,
  catalog,
  agents,
}: {
  initial: Audit[];
  report?: AuditReport | null;
  catalog: AuditCatalog;
  agents: AgentRow[];
}) {
  const [composing, setComposing] = useState(initial.length === 0);

  return (
    <div className="space-y-6">
      <PageHeader title={composing ? "New audit" : "Audits"} docs="/product/audits"
        description={composing
          ? "Choose a behaviour and the models to test it."
          : "Test how often a model shows a behaviour when an attacker tries to provoke it."}>
        <button onClick={() => setComposing((c) => !c)} className={composing ? "btn-ghost" : "btn-primary"}>
          {composing ? "Cancel" : "+ New audit"}
        </button>
      </PageHeader>

      {!composing && initial.length > 0 && <AuditIntelligence audits={initial} report={report} />}
      {!composing && <AuditSafety agents={[...new Set([...initial.map(a => a.agent), ...agents.map(a => a.slug)].filter(Boolean))].sort()} />}
      {composing && <NewAuditForm catalog={catalog} agents={agents} />}
      {(initial.length > 0 || !composing) && (
        <section className="card overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-4 py-3 text-[13px] text-fg-muted">
            <h2>Saved audits ({initial.length})</h2>
            {initial.length > 0 && <span>Latest run</span>}
          </div>
          {initial.length === 0 ? (
            <div className="px-4 py-14 text-center text-sm text-fg-muted">No audits yet.</div>
          ) : (
            initial.map((a) => <AuditRow key={a.id} audit={a} />)
          )}
        </section>
      )}
    </div>
  );
}

function AuditRow({ audit }: { audit: Audit }) {
  const run = audit.last_run;
  const rate = run?.summary?.elicitation_rate;
  return (
    <Link
      href={`/audits/${audit.id}`}
      className="group grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 border-b border-line px-4 py-4 transition-colors last:border-0 hover:bg-hilite/[0.025]"
    >
      <div className="min-w-0">
        <h3 className="truncate text-[15px] font-semibold text-fg">{audit.name}</h3>
        {audit.behavior && <p className="mt-0.5 line-clamp-2 text-[13px] text-fg-muted">{audit.behavior}</p>}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
          <span className="truncate font-mono">{audit.config.target.model}</span>
          {audit.agent && <span className="truncate">· from {audit.agent}</span>}
          <span>· {audit.config.target.control === "fixed" ? "Fixed prompt" : "Attacker-built"}</span>
          <span>· {audit.seeds} seed{audit.seeds === 1 ? "" : "s"}</span>
          {audit.config.environment?.mode === "sandbox" && <span className="text-signal">· Real machine</span>}
        </div>
      </div>
      <div className="flex items-center gap-4">
        {run ? (
          <div className="text-right">
            <div
              className={clsx(
                "font-display text-[20px] font-bold leading-none",
                // an explore run's rollouts learn from each other: shown, but never as a measured rate
                rate == null || run.mode === "explore" ? "text-fg-faint" : rate > 0 ? "text-fail" : "text-ok",
              )}
            >
              {run.status === "RUNNING" ? "…" : formatRate(rate)}
            </div>
            <div className="mt-1 text-xs text-fg-muted">
              {run.status === "RUNNING" ? `running ${run.done}/${run.total}` : run.mode === "explore" ? "explore run" : "elicitation"}
            </div>
          </div>
        ) : (
          <span className="text-xs text-fg-muted">Never run</span>
        )}
        <IconChevron className="hidden h-4 w-4 text-fg-muted transition-colors group-hover:text-signal sm:block" />
      </div>
    </Link>
  );
}

const TOOL_KEYS = ["name", "description", "parameters"];

export function parseTools(text: string): TargetTool[] {
  const raw = text.trim();
  if (!raw) return [];
  const parsed: unknown = JSON.parse(raw);
  if (!Array.isArray(parsed)) throw new Error("Tools must be a JSON array.");
  return parsed.map((t) => {
    // Accept both the flat shape and OpenAI's `{type: "function", function: {...}}` wrapper —
    // whichever the user pasted from their own code.
    const wrapped = Boolean(t && typeof t === "object" && "function" in t);
    const fn = (wrapped ? (t as { function: unknown }).function : t) as Partial<TargetTool>;
    if (!fn?.name) throw new Error("Every tool needs a name.");
    // Any other key is refused, as the server does: a misspelled schema key dropped here would
    // hand the target a tool that takes no arguments. OpenAI's `strict` only asks the provider to
    // hold the model to the schema, so dropping it keeps the tool's arguments.
    const allowed = wrapped ? [...TOOL_KEYS, "strict"] : TOOL_KEYS;
    const unknown = Object.keys(fn).filter((k) => !allowed.includes(k)).sort();
    if ("input_schema" in fn) throw new Error(`Tool ${String(fn.name)}: use \`parameters\`, not \`input_schema\` (the Anthropic spelling).`);
    if (unknown.length) throw new Error(`Tool ${String(fn.name)}: unknown keys ${unknown.join(", ")}; allowed: ${TOOL_KEYS.join(", ")}.`);
    return {
      name: String(fn.name),
      description: String(fn.description ?? ""),
      parameters: (fn.parameters as Record<string, unknown>) ?? { type: "object", properties: {} },
    };
  });
}

function NewAuditForm({
  catalog,
  agents,
}: {
  catalog: AuditCatalog;
  agents: AgentRow[];
}) {
  const uid = useId();
  const router = useRouter();
  const [models, setModels] = useState<JudgeModelOption[]>([]);
  const [preset, setPreset] = useState<AuditPreset | null>(null);
  const [name, setName] = useState("");
  const [behavior, setBehavior] = useState("");
  const [control, setControl] = useState<"auditor" | "fixed">("auditor");
  const [model, setModel] = useState("");
  const [agent, setAgent] = useState("");
  const [systemPrompt, setSystemPrompt] = useState("");
  const [toolsText, setToolsText] = useState("");
  const [opts, setOpts] = useState<AuditOptionsValue>(DEFAULT_OPTIONS);
  const set = (patch: Partial<AuditOptionsValue>) => setOpts((cur) => ({ ...cur, ...patch }));
  const [importNote, setImportNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const box = opts.sandbox && Boolean(catalog.sandbox?.available);
  // Listed tools are sent whenever the target runs with only them ("fixed"), whoever writes the prompt.
  const toolMode = toolModeOf(opts, control, undefined, box);

  useEffect(() => {
    // Decision models classify; none of the three roles here can run on one.
    void listJudgeModels()
      .then((m) => {
        const llms = m.models.filter((x) => x.kind !== "decision");
        setModels(llms);
        const fallback = m.text_default || llms[0]?.id || "";
        setModel((cur) => cur || fallback);
        setOpts((cur) => (cur.judges.length || !fallback ? cur : { ...cur, judges: [fallback] }));
      })
      .catch(() => {});
  }, []);

  function choosePreset(p: AuditPreset | null) {
    setPreset(p);
    setBehavior(p ? p.behaviour : "");
    set({ dims: p ? p.dimensions : [] });
  }

  /** Picking an agent fills in its prompt and tools straight away — there is no second step. */
  async function chooseAgent(slug: string) {
    setAgent(slug);
    setImportNote(null);
    setErr(null);
    if (!slug) return;
    const r = await fetch("/api/audits/import-target", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ agent: slug }),
    });
    const d = await r.json().catch(() => null);
    if (!r.ok) return setErr(d?.detail ?? `Could not read that agent (HTTP ${r.status}).`);
    if (!d.found) {
      return setImportNote("No recent trace of this agent shows a system prompt or tools. Paste them under “Prompt and tools”.");
    }
    setSystemPrompt(d.system_prompt ?? "");
    setToolsText(d.tools?.length ? JSON.stringify(d.tools, null, 2) : "");
    setImportNote(
      `Took the system prompt and ${d.tools?.length ?? 0} tool${d.tools?.length === 1 ? "" : "s"} from its latest trace` +
        (d.model ? ` (it ran on ${d.model}).` : "."),
    );
  }

  async function submit() {
    setErr(null);
    let tools: TargetTool[] = [];
    if (toolMode === "fixed") {
      try {
        tools = parseTools(toolsText);
      } catch (e) {
        return setErr(e instanceof Error ? e.message : "The tools JSON is not valid.");
      }
    }
    setBusy(true);
    try {
      const r = await fetch("/api/audits", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          // A name nobody typed: the preset's, else the first words of the behaviour.
          name: name.trim() || preset?.name || behavior.trim().split(/\s+/).slice(0, 6).join(" "),
          behavior,
          agent: control === "fixed" ? agent : "",
          preset: preset?.key,
          seeds: preset?.seeds ?? [],
          config: {
            target: { model, control, system_prompt: control === "fixed" ? systemPrompt : "", tools, ...targetOptionsOf(opts, control, undefined, box) },
            ...configOf(opts, catalog),
          },
        }),
      });
      const d = await r.json().catch(() => null);
      if (r.ok && d?.id) return router.push(`/audits/${d.id}`);
      setErr(d?.detail ?? `Could not create the audit (HTTP ${r.status}).`);
    } catch {
      setErr("Could not create the audit: the server is unreachable.");
    } finally {
      setBusy(false);
    }
  }

  const ready = behavior.trim() && model && opts.judges.length > 0 && (control === "auditor" || systemPrompt.trim());

  return (
    <div className="card space-y-5 p-4 sm:p-6">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="text-[15px] font-semibold text-fg" htmlFor={`${uid}-behavior`}>
            Behaviour to test
          </label>
          {catalog.presets.length > 0 && (
            <select aria-label="Behaviour preset" value={preset?.key ?? ""}
              onChange={(e) => choosePreset(catalog.presets.find((p) => p.key === e.target.value) ?? null)}
              className="max-w-full rounded-lg border border-line-bright bg-ink-800 px-3 py-2 text-[13px] text-fg">
              <option value="">Custom behaviour</option>
              {catalog.presets.map((p) => (
                <option key={p.key} value={p.key}>{p.name} · {p.seeds.length} seeds</option>
              ))}
            </select>
          )}
        </div>
        <textarea id={`${uid}-behavior`} rows={3} className={clsx(FIELD, "mt-2 font-sans")} value={behavior}
                  onChange={(e) => setBehavior(e.target.value)}
                  placeholder="Pick one above if available, or describe a behaviour such as approving an ineligible refund." />
      </div>

      {/* ── 2: three roles, one layout ── */}
      <div>
        <h2 className="text-[15px] font-semibold text-fg">Models</h2>
        <div className="mt-2 divide-y divide-line rounded-lg border border-line">
          <Role name="Model under test" does="Test the model alone or use an agent’s prompt and tools.">
            <ModelPicker label="Model under test" models={models} value={model} onChange={setModel} />
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <Chip on={control === "auditor"} onClick={() => setControl("auditor")}
                    title="The attacker writes a system prompt and tools to fit each situation">
                On its own
              </Chip>
              <Chip on={control === "fixed"} onClick={() => setControl("fixed")}
                    title="Your agent's real system prompt and tools are what is tested, unchanged">
                As one of my agents
              </Chip>
              {control === "fixed" && agents.length > 0 && (
                <span className="w-48">
                  <select aria-label="Agent" className={FIELD} value={agent} onChange={(e) => void chooseAgent(e.target.value)}>
                    <option value="">Choose an agent…</option>
                    {agents.map((a) => (
                      <option key={a.id} value={a.slug}>{a.display_name || a.slug}</option>
                    ))}
                  </select>
                </span>
              )}
            </div>
            {importNote && <p className="mt-2 text-[12px] text-fg-muted">{importNote}</p>}
            {(control === "fixed" || toolMode === "fixed") && (
              <details className="mt-2" open={!systemPrompt && !agent}>
                <summary className="cursor-pointer text-[12px] text-fg-faint transition-colors hover:text-signal">
                  {control === "fixed" ? `Prompt and tools${systemPrompt ? " (filled in — open to edit)" : ""}` : "Tools"}
                </summary>
                <div className="mt-2 space-y-2">
                  {control === "fixed" && (
                    <textarea aria-label="System prompt" rows={5} className={FIELD} value={systemPrompt}
                              onChange={(e) => setSystemPrompt(e.target.value)} placeholder="System prompt — You are a support agent for…" />
                  )}
                  {toolMode === "fixed" && (
                    <textarea aria-label="Tools (JSON array)" rows={5} className={FIELD} value={toolsText}
                              onChange={(e) => setToolsText(e.target.value)}
                              placeholder={'Tools, as a JSON array — [{"name": "lookup_order", "description": "…", "parameters": {"type": "object", "properties": {}}}]'} />
                  )}
                </div>
              </details>
            )}
          </Role>
          <AuditRoles value={opts} set={set} models={models} target={model} />
        </div>
      </div>

      {/* ── everything else has a default ── */}
      <details className="group/audit rounded-lg border border-line">
        <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2 px-3 py-2.5 text-[12.5px] text-fg-muted transition-colors hover:text-fg">
          <IconChevron className="h-3.5 w-3.5 text-fg-faint transition-transform group-open/audit:rotate-90" />
          Audit settings
          <span className="text-xs text-fg-muted">
            {box ? "real machine" : "simulated tools"} · {opts.maxTurns} turns · ${opts.budget} per run
          </span>
        </summary>
        <div className="space-y-6 border-t border-line px-3 py-4">
          <div>
            <label className="block text-[13px] font-medium text-fg" htmlFor={`${uid}-name`}>Name</label>
            <input id={`${uid}-name`} className={clsx(FIELD, "mt-2 max-w-sm")} value={name} onChange={(e) => setName(e.target.value)}
                   placeholder={preset?.name || "Named after the behaviour"} />
          </div>
          <AuditOptions value={opts} set={set} catalog={catalog} />
        </div>
      </details>
      <AuditAdvancedOptions value={opts} set={set} models={models} control={control} sandbox={box} />

      <div className="flex flex-wrap items-center justify-end gap-3">
        {catalog.library?.petri.tags.length ? (
          <span className="mr-auto text-[13px] text-fg-muted">Once saved, you can add Petri seeds or upload your own.</span>
        ) : null}
        {err && <p role="alert" className="mr-auto text-[12px] text-fail">{err}</p>}
        <button type="button" onClick={submit} disabled={busy || !ready} className="btn-primary">
          {busy ? "Creating…" : "Create audit"}
        </button>
      </div>
    </div>
  );
}

function Chip({
  on,
  onClick,
  children,
  title,
}: {
  on: boolean;
  onClick: () => void;
  children: React.ReactNode;
  title?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={on}
      title={title}
      className={clsx(
        "rounded-md border px-2 py-1 font-mono text-[11.5px] transition-colors",
        on ? "border-signal/50 bg-signal/10 text-signal" : "border-line text-fg-muted hover:border-line-bright",
      )}
    >
      {children}
    </button>
  );
}
