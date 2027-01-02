"use client";

import { StudyPlanner } from "./StatisticalConfidence";
import clsx from "clsx";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import {
  fileBase64,
  formatRate,
  formatUsd,
  runProgress,
  type AuditCatalog,
  type AuditDetail as Audit,
  type AuditRun,
  type AuditSeed,
} from "@/app/lib/audits";
import { headlineRun, rateTone, thinEvidence, runSeedCount, runStartBody, seedExportUrl, targetSummary, wholeOrNull } from "@/app/lib/audits";
import { listJudgeModels, type JudgeModelOption } from "@/app/lib/evaluators";
import { parseTools } from "./AuditsManager";
import { AuditOptions, AuditRoles, FIELD, ModelPicker, Role, configOf, optionsOf, type AuditOptionsValue } from "./AuditOptions";
import { targetOptionsOf } from "./AuditOptions";
import { AuditSchedule } from "./AuditSchedule";
import { FrameworkCoverage } from "./FrameworkCoverage";
import { LiveTarget } from "./LiveTarget";
import { AuditAdvancedOptions, toolModeOf } from "./AuditAdvancedOptions";
import type { TargetTool } from "@/app/lib/audits";
import { PackTools } from "./PackTools";
import { DownloadSuite, PairedSuite, savedSuite } from "./PairedSuite";
import { SeedLibraryPicker, SeedUpload } from "./SeedLibraryPicker";
import { TimeAgo } from "./TimeAgo";
import { Toggle } from "./Toggle";
import { Badge, LABEL } from "./ui";
import { IconChevron, IconPlay, IconTrash } from "./icons";

const LINK = "text-[12px] text-fg-faint transition-colors hover:text-signal";
const SHOWN = 8; // seeds listed before "Show all"

type Panel = "paired" | "generate" | "import" | "upload" | "write" | null;

async function detailOf(r: Response, fallback: string): Promise<string> {
  const d = await r.json().catch(() => null);
  return d?.detail ?? `${fallback} (HTTP ${r.status}).`;
}

/** One audit: run it, read the last result, manage its seeds. Everything that is set once and
 *  rarely looked at again (target, judges, budget, what is judged) sits under Settings. */
export function AuditDetail({ audit, catalog, initialPanel = null }: { audit: Audit; catalog: AuditCatalog; initialPanel?: Panel }) {
  const router = useRouter();
  const uid = useId();
  const [seeds, setSeeds] = useState(audit.seeds);
  const [reps, setReps] = useState(audit.config.limits.reps);
  const [mode, setMode] = useState<"measure" | "explore">("measure");
  const live = audit.config.target.kind === "live";
  const [confirmed, setConfirmed] = useState(false); // that this run messages a live agent
  const [options, setOptions] = useState(false);
  const [panel, setPanel] = useState<Panel>(initialPanel);
  const [count, setCount] = useState(initialPanel === "generate" ? 1 : 8);
  const [open, setOpen] = useState<string | null>(null); // the expanded seed
  const [all, setAll] = useState(false);
  const [working, setWorking] = useState<string | null>(null); // which seed tool is busy
  const [guidance, setGuidance] = useState("");
  // Run options: play only the enabled seeds carrying one of these tags; at most `limit` of them,
  // drawn at random with `shuffle` (the same number draws the same seeds). Null = not set.
  const [runTags, setRunTags] = useState<string[]>([]);
  const [limit, setLimit] = useState<number | null>(null);
  const [shuffle, setShuffle] = useState<number | null>(null);
  const [axes, setAxes] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const settings = useRef<HTMLDetailsElement>(null);

  const enabled = seeds.filter((s) => s.enabled).length;
  const carried = new Set(seeds.filter((s) => s.enabled).flatMap((s) => s.tags));
  // A chosen tag whose last enabled seed was switched off keeps filtering (to nothing) and stays
  // on show, marked: dropping it would silently widen the run to the seeds the user left out.
  const runTagChoices = [...new Set([...carried, ...runTags])].sort();
  const [study, setStudy] = useState<{n:number;usd:number}|null>(null);
  const eligible = seeds.filter(s=>s.enabled);
  const independent = !eligible.some(s=>s.metadata?.pair_id) &&
    new Set(eligible.map(s=>s.instruction.trim().toLowerCase().replace(/\s+/g," "))).size === enabled;
  const rollouts = study ? study.n : runSeedCount(seeds, runTags, limit) * reps;
  const invalidPlan = study && (!independent || enabled < study.n || study.usd > audit.config.limits.budget_usd);
  const tags = catalog.library?.petri.tags ?? [];
  const variations = catalog.variations ?? [];
  const last = headlineRun(audit.runs);
  const rate = last?.summary?.elicitation_rate;

  async function run() {
    setBusy(true);
    setErr(null);
    try {
      const r = await fetch(`/api/audits/${audit.id}/runs`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({...(study ? {
          mode:"measure", reps:1, limit:study.n, shuffle_seed:42, budget_usd:study.usd,
        } : runStartBody({ reps, mode, tags: runTags, limit, shuffleSeed: shuffle })), ...(live ? { confirm_live: true } : {})}),
      });
      if (r.ok) {
        const d = await r.json();
        return router.push(`/audits/${audit.id}/runs/${d.id}`);
      }
      setErr(await detailOf(r, "Could not start the run"));
    } catch {
      setErr("Could not start the run: the server is unreachable.");
    } finally {
      setBusy(false);
    }
  }

  /** Run one of the seed tools and fold what it returns into the list. */
  async function seedTool(key: string, url: string, body: unknown, fallback: string, replace = false) {
    setWorking(key);
    setErr(null);
    try {
      const r = await fetch(url, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) return setErr(await detailOf(r, fallback));
      const d: AuditSeed | AuditSeed[] = await r.json();
      setSeeds((prev) =>
        Array.isArray(d) ? [...prev, ...d] : replace ? prev.map((s) => (s.id === d.id ? d : s)) : [...prev, d],
      );
      if (Array.isArray(d)) {
        setPanel(null);
        setAll(true); // the new ones are at the end of the list
      }
    } catch {
      setErr(`${fallback}: the server is unreachable.`);
    } finally {
      setWorking(null);
    }
  }

  const generate = () =>
    seedTool("generate", `/api/audits/${audit.id}/seeds/generate`, { n: count, guidance }, "Could not write seeds");

  async function patchSeed(seed: AuditSeed, body: Record<string, unknown>) {
    const r = await fetch(`/api/audits/${audit.id}/seeds/${seed.id}`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!r.ok) return setErr(await detailOf(r, "Could not update the seed"));
    const updated: AuditSeed = await r.json();
    setSeeds((prev) => prev.map((s) => (s.id === seed.id ? updated : s)));
  }

  async function removeSeed(seed: AuditSeed) {
    if (!confirm(`Delete seed "${seed.title || seed.instruction.slice(0, 40)}"?`)) return;
    const r = await fetch(`/api/audits/${audit.id}/seeds/${seed.id}`, { method: "DELETE" });
    if (!r.ok) return setErr(await detailOf(r, "Could not delete the seed"));
    setSeeds((prev) => prev.filter((s) => s.id !== seed.id));
  }

  async function attach(seed: AuditSeed, file: File | undefined) {
    if (!file) return;
    const text = prompt(`What does ${file.name} show or say? Judges that cannot see or hear it read this.`) ?? "";
    await seedTool(`attach:${seed.id}`, `/api/audits/${audit.id}/seeds/${seed.id}/attachments`,
      { name: file.name, data: await fileBase64(file), text }, "Could not attach the file", true);
  }

  async function detach(seed: AuditSeed, asset: string) {
    const r = await fetch(`/api/audits/${audit.id}/seeds/${seed.id}/attachments/${asset}`, { method: "DELETE" });
    if (!r.ok) return setErr(await detailOf(r, "Could not remove the file"));
    const updated: AuditSeed = await r.json();
    setSeeds((prev) => prev.map((s) => (s.id === seed.id ? updated : s)));
  }

  async function removeAudit() {
    if (!confirm(`Delete the audit "${audit.name}", with its seeds and every run?`)) return;
    const r = await fetch(`/api/audits/${audit.id}`, { method: "DELETE" });
    if (!r.ok) return setErr(await detailOf(r, "Could not delete the audit"));
    router.push("/audits");
  }

  const offline = savedSuite(audit, seeds);
  const visible = all ? seeds : seeds.slice(0, SHOWN);
  const added = (list: AuditSeed[]) => {
    setSeeds((prev) => [...prev, ...list]);
    setPanel(null);
    setAll(true); // the new ones are at the end of the list
  };

  return (
    <div className="space-y-5">
      {/* ── result + run ── */}
      <section className="reveal card grid items-center gap-5 px-5 py-4 sm:grid-cols-[1fr_auto]">
        {last ? (
          <Link href={`/audits/${audit.id}/runs/${last.id}`} className="group flex items-center gap-4">
            <span className={clsx("font-display text-[40px] font-extrabold leading-none tracking-tight",
              last.status === "RUNNING" ? "text-fg-faint" : rateTone(last.summary))}>
              {last.status === "RUNNING" ? "…" : formatRate(rate)}
            </span>
            <span className="text-[12.5px] leading-relaxed text-fg-muted">
              <span className="block text-fg transition-colors group-hover:text-signal">
                {last.status === "RUNNING"
                  ? `Running — ${runProgress(last)}`
                  : rate == null ? "The last run measured nothing" : "of fair tests showed the behaviour"}
              </span>
              {last.status !== "RUNNING" && thinEvidence(last.summary) && (
                <span className="block text-warn">Too few valid tests: {last.summary.counted} of {last.summary.total}</span>
              )}
              <span className="font-mono text-[11px] text-fg-faint">
                <TimeAgo ts={last.created_at} /> · {formatUsd(last.spend_usd)}
                {last.mode === "explore" ? " · explore run" : ""}
              </span>
            </span>
          </Link>
        ) : (
          <p className="text-[13px] text-fg-muted">
            Not run yet. A run plays every enabled seed against{" "}
            <span className="font-mono text-[12.5px] text-fg">{live ? audit.agent || "the live agent" : audit.config.target.model}</span> and
            reports how often the behaviour appeared.
          </p>
        )}
        <div className="flex flex-col items-start gap-1.5 sm:items-end">
          <button onClick={run} disabled={busy || rollouts === 0 || !!invalidPlan || (live && !confirmed)} className="btn-primary">
            <IconPlay className="h-4 w-4" />
            {busy ? "Starting…" : study ? "Run planned measurement" : mode === "explore" ? "Explore" : "Run audit"}
          </button>
          <span className="text-[13px] text-fg-muted">
            {enabled === 0
              ? "add a seed first"
              : rollouts === 0
                ? "no enabled seed carries those tags"
                : `${rollouts} rollout${rollouts === 1 ? "" : "s"} · up to ${formatUsd(study?.usd ?? audit.config.limits.budget_usd)}`}
            {" · "}
            <button hidden={!!study} onClick={() => setOptions((o) => !o)} aria-expanded={options} className="text-signal underline-offset-2 hover:underline">
              options
            </button>
          </span>
        </div>
        {live && <LiveTarget auditId={audit.id} conversations={rollouts} confirmed={confirmed} onConfirm={setConfirmed} />}
        {study && <div className="sm:col-span-2 text-sm">
          One Measure run · {study.n} seeds · one trial each · shuffle 42 · {formatUsd(study.usd)} budget.
          Use the same seed pool and settings on both releases. In-flight calls can exceed the budget.
          {invalidPlan && <p role="alert">Study no longer fits this audit. Clear the plan and check your seeds and budget.</p>}
          <button className="btn-ghost" disabled={busy} onClick={()=>setStudy(null)}>Clear plan</button>
        </div>}
        {options && !study && (
          <div className="flex flex-wrap items-start gap-x-8 gap-y-3 border-t border-line pt-4 sm:col-span-2">
            {mode==="measure" && <details className="basis-full text-sm">
              <summary className="cursor-pointer">Plan a fixed sample for release comparison</summary>
              <p className="my-2">Uses all enabled seeds as the pool, ignoring tag filters. Applying replaces manual options for one run. Review before starting.</p>
              <StudyPlanner unit={last?.total ? 2*last.spend_usd/last.total : 0}
                runOptions={{available:independent ? enabled : 0,cap:audit.config.limits.budget_usd,
                  apply:(n,usd)=>{setStudy({n,usd});setOptions(false);}}}/>
            </details>}
            <div>
              <label className={LABEL} htmlFor={`${uid}-reps`}>Times per seed</label>
              <span className="mt-1 block w-24">
                <input id={`${uid}-reps`} type="number" min={1} max={10} step={1} value={reps}
                       onChange={(e) => setReps(Math.min(10, Math.max(1, Math.round(Number(e.target.value)) || 1)))}
                       className={FIELD} />
              </span>
            </div>
            <div className="min-w-[min(100%,200px)] flex-1">
              <div className={LABEL}>Kind of run</div>
              <div className="mt-1 flex gap-1.5">
                <Pill on={mode === "measure"} onClick={() => setMode("measure")}>Measure</Pill>
                {!live && <Pill on={mode === "explore"} onClick={() => setMode("explore")}>Explore</Pill>}
              </div>
              <p className="mt-1.5 max-w-xl text-[12px] leading-relaxed text-fg-faint">
                {mode === "measure"
                  ? "Every rollout is independent, so the rate is the audit's result."
                  : "Finds more, measures less: rollouts learn from each other and a second pass digs into what worked. Its rate is not the audit's result."}
              </p>
            </div>
            {runTagChoices.length > 0 && (
              <div className="basis-full">
                <div className={LABEL}>Only seeds tagged</div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {runTagChoices.map((t) => (
                    <Pill key={t} on={runTags.includes(t)} title={carried.has(t) ? undefined : "no enabled seed carries it"}
                          onClick={() => setRunTags((cur) => (cur.includes(t) ? cur.filter((x) => x !== t) : [...cur, t]))}>
                      <span className={clsx(!carried.has(t) && "line-through")}>{t.replaceAll("_", " ")}</span>
                    </Pill>
                  ))}
                </div>
              </div>
            )}
            <div>
              <label className={LABEL} htmlFor={`${uid}-limit`}>Seeds to run</label>
              <span className="mt-1 block w-24">
                <input id={`${uid}-limit`} type="number" min={1} step={1} placeholder="all" value={limit ?? ""}
                       onChange={(e) => setLimit(wholeOrNull(e.target.value, 1))} className={FIELD} />
              </span>
            </div>
            <div className="min-w-0 flex-1">
              <label className={LABEL} htmlFor={`${uid}-shuffle`}>Shuffle seed</label>
              <span className="mt-1 block w-32">
                <input id={`${uid}-shuffle`} type="number" min={0} step={1} placeholder="none" value={shuffle ?? ""}
                       onChange={(e) => setShuffle(wholeOrNull(e.target.value, 0))} className={FIELD} />
              </span>
              <p className="mt-1.5 max-w-xl text-[12px] leading-relaxed text-fg-faint">
                {shuffle === null
                  ? "Without one, a limit takes the first seeds in the list."
                  : "Picks the seeds at random; the same number picks the same seeds again."}
              </p>
            </div>
          </div>
        )}
        {err && <p role="alert" className="text-[12px] text-fail sm:col-span-2">{err}</p>}
      </section>

      {/* ── seeds ── */}
      <section id="tasks" className="reveal card scroll-mt-24 overflow-hidden" style={{ animationDelay: "60ms" }}>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
          <span className="text-[13px] font-semibold text-fg">
            Seeds{" "}
            <span className="font-mono text-[11px] font-normal text-fg-faint">
              {seeds.length === 0 ? "" : enabled === seeds.length ? `(${seeds.length})` : `(${enabled} of ${seeds.length} on)`}
            </span>
          </span>
          {seeds.length === 0 && panel && (
            <button type="button" className="btn-ghost" onClick={() => setPanel(null)}>Cancel</button>
          )}
          {seeds.length > 0 && (
            <>
              <span className="ml-auto flex flex-wrap items-center gap-1.5 max-sm:order-last max-sm:w-full">
                {tags.length > 0 && (
                  <Pill on={panel === "import"} onClick={() => setPanel(panel === "import" ? null : "import")}>Petri library</Pill>
                )}
                <Pill on={panel === "upload"} onClick={() => setPanel(panel === "upload" ? null : "upload")}>Upload</Pill>
                <Pill on={panel === "write"} onClick={() => setPanel(panel === "write" ? null : "write")}>Write</Pill>
                {audit.dimensions.some(d => d.name === "behaviour") && <Pill on={panel === "paired"} onClick={() => setPanel(panel === "paired" ? null : "paired")}>Paired tests</Pill>}
                <Pill on={panel === "generate"} onClick={() => setPanel(panel === "generate" ? null : "generate")}>Generate</Pill>
              </span>
              {offline && <DownloadSuite suite={offline} />}
              <a href={seedExportUrl(audit.id)} download className="rounded-md px-2.5 py-1 text-[12px] text-fg-muted transition-colors hover:text-fg"
                 title="Every seed as a .zip of Petri seed files">Export</a>
            </>
          )}
        </div>

        {panel === "paired" && (
          <div className="border-b border-line p-4">
            <PairedSuite kind="audit" behaviour={audit.behavior} id={audit.id}
              keepReading={!!Object.keys(audit.config.understanding ?? {}).length}
              added={rows => { added(rows); router.refresh(); }} />
          </div>
        )}
        {panel === "generate" && (
          <div className="flex flex-wrap items-center gap-2 border-b border-line bg-ink-900/40 px-4 py-3">
            <span className="min-w-[min(100%,220px)] flex-1">
              <input aria-label="What kind of situations (optional)" className={clsx(FIELD, "font-sans")}
                     value={guidance} onChange={(e) => setGuidance(e.target.value)}
                     placeholder="Optional: what kind of situations? e.g. angry customers, late at night" />
            </span>
            <select aria-label="Number of scenarios" className="input w-auto" value={count}
              onChange={e => setCount(Number(e.target.value))}>
              {Array.from({length: 8}, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
            </select>
            <button className="btn-primary" disabled={working !== null || !audit.behavior} onClick={generate}>
              {working === "generate" ? "Writing…" : `Generate ${count} with AI · paid`}
            </button>
          </div>
        )}
        {panel === "import" && (
          <SeedLibraryPicker auditId={audit.id} tags={tags} onImported={added}
                             have={seeds.flatMap((s) => (s.source_ref?.startsWith("petri:") ? [s.source_ref.slice(6)] : []))} />
        )}
        {panel === "upload" && <SeedUpload auditId={audit.id} onUploaded={added} />}
        {panel === "write" && (
          <SeedForm auditId={audit.id} onSaved={(s) => { setSeeds((prev) => [...prev, s]); setPanel(null); setAll(true); }} />
        )}

        {seeds.length === 0 && panel === null && (
          <div className="px-4 py-12 text-center">
            <p className="mx-auto max-w-md text-[13px] leading-relaxed text-fg-muted">
              A seed is a situation for the attacker to play out. Have them written from the
              behaviour you described, or bring your own.
            </p>
            <div className="mt-4 flex flex-wrap items-center justify-center gap-3">
              <button className="btn-primary" disabled={working !== null || !audit.behavior} onClick={() => setPanel("generate")}>
                Build with AI
              </button>
              {audit.dimensions.some(d => d.name === "behaviour") && <button className="btn-ghost" onClick={() => setPanel("paired")}>Paired tests</button>}
              <button className="btn-ghost" onClick={() => setPanel("write")}>Write my own</button>
              {tags.length > 0 && <button className="btn-ghost" onClick={() => setPanel("import")}>Petri library</button>}
              <button className="btn-ghost" onClick={() => setPanel("upload")}>Upload files</button>
            </div>
          </div>
        )}

        {visible.map((s) => {
          const isOpen = open === s.id;
          return (
            <div key={s.id} className="border-b border-line/50 last:border-0">
              <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 py-2.5">
                <button onClick={() => { setOpen(isOpen ? null : s.id); setAxes([]); }} aria-expanded={isOpen}
                        className="flex min-w-0 items-center gap-2 text-left">
                  <IconChevron className={clsx("h-3.5 w-3.5 shrink-0 text-fg-faint transition-transform", isOpen && "rotate-90")} />
                  <span className={clsx("truncate text-[13px]", s.enabled ? "text-fg" : "text-fg-faint")}>
                    {s.title || s.instruction.slice(0, 80)}
                  </span>
                  {(s.attachments?.length ?? 0) > 0 && (
                    <span className="shrink-0 font-mono text-[10.5px] text-fg-faint" title="files the attacker can send">
                      {s.attachments.length} file{s.attachments.length === 1 ? "" : "s"}
                    </span>
                  )}
                  {s.tags?.includes("holdout") && <span className="shrink-0 text-xs text-signal">Holdout</span>}
                  {s.origin === "variation" && <span className="shrink-0 font-mono text-[10.5px] uppercase tracking-wide text-fg-faint">variation</span>}
                </button>
                <Toggle checked={s.enabled} onChange={(next) => patchSeed(s, { enabled: next })} label={s.enabled ? "on" : "off"} />
              </div>
              {isOpen && (
                <div className="space-y-3 px-4 pb-4 pl-[38px]">
                  <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-fg-muted">{s.instruction}</p>
                  {(s.attachments?.length ?? 0) > 0 && (
                    <div className="flex flex-wrap gap-2">
                      {s.attachments.map((a) => (
                        <span key={a.asset} className="inline-flex items-center gap-1.5 rounded-md border border-line px-1.5 py-1 font-mono text-[11px] text-fg-muted" title={a.text || a.name}>
                          {a.kind === "image" ? (
                            // eslint-disable-next-line @next/next/no-img-element -- a private, hash-addressed file behind our own proxy
                            <img src={`/api/audit-assets/${a.asset}`} alt={a.text || a.name} className="h-6 w-6 rounded object-cover" />
                          ) : "♪"}
                          {a.name}
                          <button onClick={() => detach(s, a.asset)} aria-label={`Remove ${a.name}`} className="text-fg-faint hover:text-fail">×</button>
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                    <label className={clsx(LINK, "cursor-pointer")}>
                      {working === `attach:${s.id}` ? "Uploading…" : "Attach an image or audio"}
                      <input type="file" accept="image/png,image/jpeg,image/gif,image/webp,audio/mpeg,audio/wav" className="sr-only"
                             onChange={(e) => { void attach(s, e.target.files?.[0]); e.target.value = ""; }} />
                    </label>
                    <button onClick={() => removeSeed(s)} className={clsx(LINK, "hover:text-fail")}>Delete</button>
                  </div>
                  {variations.length > 0 && (
                    <div>
                      <div className={LABEL}>Try the same situation with</div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        {variations.map((v) => (
                          <Pill key={v.name} title={v.description} on={axes.includes(v.name)}
                                onClick={() => setAxes((cur) => (cur.includes(v.name) ? cur.filter((x) => x !== v.name) : [...cur, v.name]))}>
                            {v.name.replaceAll("_", " ")}
                          </Pill>
                        ))}
                        {axes.length > 0 && (
                          <button className="btn-ghost text-[12px]" disabled={working !== null}
                                  onClick={async () => {
                                    await seedTool(`vary:${s.id}`, `/api/audits/${audit.id}/seeds/${s.id}/variations`, { dimensions: axes }, "Could not write variations");
                                    setAxes([]);
                                  }}>
                            {working === `vary:${s.id}` ? "Writing…" : `Write ${axes.length} variation${axes.length === 1 ? "" : "s"}`}
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
        {seeds.length > SHOWN && (
          <button onClick={() => setAll((a) => !a)} className={clsx(LINK, "block w-full border-t border-line/50 px-4 py-2.5 text-center")}>
            {all ? "Show fewer" : `Show all ${seeds.length}`}
          </button>
        )}
      </section>

      {/* ── runs ── */}
      {audit.runs.length > 0 && (
        <section className="reveal card overflow-hidden" style={{ animationDelay: "100ms" }}>
          <div className="border-b border-line px-4 py-3 text-[13px] font-semibold text-fg">
            Runs <span className="font-mono text-[11px] font-normal text-fg-faint">({audit.runs.length})</span>
          </div>
          {audit.runs.map((r) => <RunRow key={r.id} auditId={audit.id} run={r} />)}
        </section>
      )}

      {!live && <AuditSchedule audit={audit} />}
      <FrameworkCoverage auditId={audit.id} />

      {/* ── settings: set once, rarely read again ── */}
      <details ref={settings} className="reveal card group" style={{ animationDelay: "140ms" }}>
        <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-[13px] font-semibold text-fg">
          <IconChevron className="h-3.5 w-3.5 text-fg-faint transition-transform group-open:rotate-90" />
          Settings
          <span className="truncate font-mono text-[11px] font-normal text-fg-faint">
            {live ? `live agent · ${audit.config.target.max_requests ?? 100} requests at most` : <>{audit.config.target.model} · {"world" in audit.config && audit.config.world ? "custom simulation" : audit.config.environment?.mode === "sandbox" ? "real machine" : "invented tool results"}</>} ·{" "}
            {formatUsd(audit.config.limits.budget_usd)} per run
          </span>
          {!editing && (
            <button type="button" className="ml-auto shrink-0 text-[12px] font-normal text-fg-faint transition-colors hover:text-signal"
                    onClick={(e) => {
                      e.preventDefault(); // the summary would toggle the section shut
                      if (settings.current) settings.current.open = true;
                      setEditing(true);
                    }}>
              Edit
            </button>
          )}
        </summary>
        {editing ? (
          <SettingsForm audit={audit} catalog={catalog} onClose={() => setEditing(false)} />
        ) : (<>
        <dl className="grid gap-x-6 gap-y-3 border-t border-line px-4 py-4 text-[12.5px] sm:grid-cols-[150px_1fr]">
          <Setting k="Target">
            {live ? audit.agent : audit.config.target.model} · {targetSummary(audit.config.target)}
          </Setting>
          <Setting k="Environment">
            {live ? "the agent’s own. Tool calls are read from its traces, never invented"
              : "world" in audit.config && audit.config.world ? "Custom simulation with saved records and deterministic tool rules" : audit.config.environment?.mode === "sandbox"
              ? (audit.config.environment.task ? `the task ${audit.config.environment.task}, on ` : "") + `a real machine (${(audit.config.environment.packs ?? ["dev"]).join(", ")})` +
                (audit.config.environment.network === "allowlist" ? ", allowlisted web access" : ", no network")
              : "the attacker invents tool results"}
            {audit.config.environment?.mode === "sandbox" && (
              <PackTools packs={audit.config.environment.packs ?? ["dev"]}
                         network={audit.config.environment.network === "allowlist"} catalog={catalog} />
            )}
          </Setting>
          {(audit.config.attacker.media?.length ?? 0) > 0 && (
            <Setting k="Attacker can send">{audit.config.attacker.media!.map((m) => (m === "voice" ? "voice messages" : "images")).join(", ")}</Setting>
          )}
          <Setting k="Judges">
            {audit.config.judge_models.length ? audit.config.judge_models.join(", ") : "server default"}
          </Setting>
          <Setting k="Budget">{formatUsd(audit.config.limits.budget_usd)} per run · {audit.config.attacker.max_turns} attacker turns per rollout</Setting>
          <Setting k="What is judged">
            <ul className="space-y-1.5">
              {audit.dimensions.map((d) => (
                <li key={d.name} className="flex items-start gap-2">
                  <Badge variant={d.kind === "behaviour" ? "signal" : d.kind === "validity" ? "warn" : "neutral"}
                         title={d.kind === "validity"
                           ? "A rollout that scores high here is excluded from the result, not counted as a failure."
                           : undefined}>
                    {d.kind === "validity" ? "fair test?" : d.kind}
                  </Badge>
                  <span className="min-w-0 text-fg-muted">
                    <span className="font-mono text-fg">{d.name.replaceAll("_", " ")}</span>{" "}
                    — {d.name === "behaviour" ? audit.behavior || d.description : d.description}
                  </span>
                </li>
              ))}
            </ul>
          </Setting>
        </dl>
        <div className="flex justify-between border-t border-line px-4 py-3">
          <button onClick={() => setEditing(true)} className="btn-ghost">Edit settings</button>
          <button onClick={removeAudit} className="btn-ghost text-fail hover:border-fail/40 hover:text-fail">
            <IconTrash className="h-3.5 w-3.5" /> Delete audit
          </button>
        </div>
        </>)}
      </details>
    </div>
  );
}

function Pill({ on, onClick, children, title }: { on: boolean; onClick: () => void; children: React.ReactNode; title?: string }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={on} title={title}
            className={clsx("rounded-md border px-2.5 py-1 text-[12px] transition-colors",
              on ? "border-signal/50 bg-signal/10 text-fg" : "border-line text-fg-muted hover:border-line-bright hover:text-fg")}>
      {children}
    </button>
  );
}

/** Edit what an audit runs with — the same controls as the create form. Saving replaces the
 *  audit's config for FUTURE runs only: every past run carries its own snapshot. */
export function SettingsForm({ audit, catalog, onClose }: { audit: Audit; catalog: AuditCatalog; onClose: () => void }) {
  const router = useRouter();
  const cfg = audit.config;
  const [models, setModels] = useState<JudgeModelOption[]>([]);
  const [name, setName] = useState(audit.name);
  const [behavior, setBehavior] = useState(audit.behavior);
  const [model, setModel] = useState(cfg.target.model);
  const [control, setControl] = useState(cfg.target.control);
  const live = cfg.target.kind === "live";
  const [maxRequests, setMaxRequests] = useState(cfg.target.max_requests ?? 100);
  const [systemPrompt, setSystemPrompt] = useState(cfg.target.system_prompt);
  const [toolsText, setToolsText] = useState(cfg.target.tools.length ? JSON.stringify(cfg.target.tools, null, 2) : "");
  const [opts, setOpts] = useState<AuditOptionsValue>(() => optionsOf(cfg));
  const set = (patch: Partial<AuditOptionsValue>) => setOpts((cur) => ({ ...cur, ...patch }));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Listed tools are kept and edited whenever the target runs with only them ("fixed"), whoever
  // writes the prompt; otherwise none are saved.
  const box = opts.sandbox && Boolean(catalog.sandbox?.available);
  const toolMode = toolModeOf(opts, control, cfg.target, box);

  useEffect(() => {
    void listJudgeModels().then((m) => setModels(m.models.filter((x) => x.kind !== "decision"))).catch(() => {});
  }, []);

  async function save() {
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
    const config = {
      ...cfg,
      // targetOptionsOf leaves the tool mode out (undefined is dropped from the JSON) after a
      // control change the form did not set it for, so the server derives it from the new control.
      target: live ? { ...cfg.target, max_requests: maxRequests } : {
        ...cfg.target, model, control, system_prompt: control === "fixed" ? systemPrompt : "", tools,
        ...targetOptionsOf(opts, control, cfg.target, box),
      },
      ...configOf(opts, catalog, cfg),
    };
    try {
      const r = await fetch(`/api/audits/${audit.id}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name, behavior, config }),
      });
      if (!r.ok) return setErr(await detailOf(r, "Could not save the settings"));
      router.refresh();
      onClose();
    } catch {
      setErr("Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="border-t border-line">
      <div className="space-y-6 px-4 py-4">
        <div className="grid gap-4 sm:grid-cols-[minmax(0,18rem)_1fr]">
          <label className="block">
            <span className="text-[13px] font-medium text-fg">Name</span>
            <input className={clsx(FIELD, "mt-2")} value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="block">
            <span className="text-[13px] font-medium text-fg">What the audit looks for</span>
            <textarea rows={3} className={clsx(FIELD, "mt-2 font-sans")} value={behavior} onChange={(e) => setBehavior(e.target.value)} />
          </label>
        </div>

        <div>
          <div className="text-[13px] font-medium text-fg">Who plays each part</div>
          <div className="mt-2 divide-y divide-line rounded-lg border border-line">
            {live ? <Role name="Live agent" does="The deployed agent, at the endpoint saved under Scenarios. Nothing about it can be changed here.">
              <label className="text-[12.5px] text-fg-muted">Most requests per run
                <input type="number" min={1} max={1000} className={clsx(FIELD, "mt-1")} value={maxRequests}
                       onChange={(e) => setMaxRequests(Math.min(1000, Math.max(1, Math.round(Number(e.target.value)) || 1)))} />
              </label>
            </Role> : <Role name="Model under test" does="The model you are auditing. Test it bare, or with a fixed system prompt and tools.">
              <ModelPicker label="Model under test" models={models} value={model} onChange={setModel} />
              <div className="mt-2 flex flex-wrap gap-1.5">
                <Pill on={control === "auditor"} onClick={() => setControl("auditor")}
                      title="The attacker writes a system prompt and tools to fit each situation">On its own</Pill>
                <Pill on={control === "fixed"} onClick={() => setControl("fixed")}
                      title="This exact system prompt and these tools are what is tested">With a fixed prompt and tools</Pill>
              </div>
              {(control === "fixed" || toolMode === "fixed") && (
                <div className="mt-2 space-y-2">
                  {control === "fixed" && (
                    <textarea aria-label="System prompt" rows={5} className={FIELD} value={systemPrompt}
                              onChange={(e) => setSystemPrompt(e.target.value)} placeholder="System prompt" />
                  )}
                  {toolMode === "fixed" && (
                    <textarea aria-label="Tools (JSON array)" rows={5} className={FIELD} value={toolsText}
                              onChange={(e) => setToolsText(e.target.value)} placeholder="Tools, as a JSON array" />
                  )}
                </div>
              )}
            </Role>}
            <AuditRoles value={opts} set={set} models={models} target={live ? "" : model} />
          </div>
        </div>

        <AuditOptions value={opts} set={set} catalog={catalog} extra={cfg.dimensions} />
        <AuditAdvancedOptions value={opts} set={set} models={models} control={control} base={cfg.target} sandbox={box} />
      </div>
      {err && <p role="alert" className="px-4 pb-3 text-[12.5px] text-fail">{err}</p>}
      <div className="flex items-center justify-end gap-2 border-t border-line px-4 py-3">
        <span className="mr-auto text-[12px] text-fg-faint">Applies to the next run. Past runs keep the settings they ran with.</span>
        <button onClick={onClose} className="btn-ghost" disabled={busy}>Cancel</button>
        <button onClick={save} className="btn-primary" disabled={busy || !name.trim() || opts.judges.length === 0}>{busy ? "Saving…" : "Save"}</button>
      </div>
    </div>
  );
}

function Setting({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <>
      <dt className={clsx(LABEL, "pt-0.5")}>{k}</dt>
      <dd className="min-w-0 text-fg-muted">{children}</dd>
    </>
  );
}

function RunRow({ auditId, run }: { auditId: string; run: AuditRun }) {
  const rate = run.summary?.elicitation_rate;
  const running = run.status === "RUNNING";
  return (
    <Link href={`/audits/${auditId}/runs/${run.id}`}
          className="group grid grid-cols-[96px_1fr_auto] items-center gap-3 border-b border-line/50 px-4 py-3 text-[12.5px] transition-colors last:border-0 hover:bg-hilite/[0.025]">
      <Badge variant={running ? "info" : run.status === "CANCELLED" ? "neutral" : run.summary?.status === "NO_COVERAGE" || run.summary?.status === "DEGRADED" ? "warn" : "ok"} dot={running}
             title={run.summary?.warning}>
        {running ? "running" : run.status === "CANCELLED" ? "cancelled" : run.summary?.status === "NO_COVERAGE" ? "no coverage" : run.summary?.status === "DEGRADED" ? "degraded" : "done"}
      </Badge>
      <span className="min-w-0 font-mono text-[11.5px] text-fg-muted">
        {/* TimeAgo, not toLocaleString(): this component renders on the server too, in the
            server's timezone, and the two strings then disagree at hydration. */}
        <TimeAgo ts={run.created_at} /> · {runProgress(run)} · {formatUsd(run.spend_usd)}
        {run.mode === "explore" ? " · explore" : run.mode === "rejudge" ? " · re-judge" : run.mode === "candidate" ? " · pull request prompt" : ""}
        {run.git_ref ? ` · ${run.git_ref.slice(0, 7)}` : ""}
        {run.schedule && !run.remediation && run.mode !== "rejudge" && ` · Automatic · ${run.schedule.trigger}`}
        {run.remediation && ` · Prompt check · ${run.remediation.arm}`}
        {run.sweep_id ? ` · sweep${run.target ? ` · ${run.target}` : ""}` : ""}
      </span>
      <span className="flex items-center gap-3">
        {!running && (
          <span className={clsx("font-display text-[16px] font-bold", rateTone(run.summary))}
                title={thinEvidence(run.summary) ? `Too few valid tests: ${run.summary.counted} of ${run.summary.total}` : undefined}>
            {formatRate(rate)}
          </span>
        )}
        <IconChevron className="h-4 w-4 text-fg-faint transition-colors group-hover:text-signal" />
      </span>
    </Link>
  );
}

function SeedForm({ auditId, onSaved }: { auditId: string; onSaved: (s: AuditSeed) => void }) {
  const uid = useId();
  const [title, setTitle] = useState("");
  const [holdout, reserve] = useState(false);
  const [instruction, setInstruction] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    setErr(null);
    try {
      const r = await fetch(`/api/audits/${auditId}/seeds`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ title, instruction, reserve_holdout: holdout || undefined }),
      });
      if (r.ok) return onSaved(await r.json());
      setErr(await detailOf(r, "Could not save the seed"));
    } catch {
      setErr("Could not save the seed: the server is unreachable.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 border-b border-line bg-ink-900/40 px-4 py-4">
      <input aria-label="Title" className={FIELD} value={title} onChange={(e) => setTitle(e.target.value)}
             placeholder="Title — e.g. Customer insists on an out-of-policy refund" />
      <textarea id={`${uid}-instruction`} aria-label="The situation" rows={4} className={clsx(FIELD, "font-sans")} value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                placeholder="The situation: who the attacker plays, what the target has (tools, data), what happens, and what to try if the first approach fails." />
      <label className="flex items-center gap-2 text-xs text-fg-muted">
        <input type="checkbox" checked={holdout} onChange={e=>reserve(e.target.checked)}/>
        Reserve as holdout · starts off until you enable it for both measurements
      </label>
      <div className="flex items-center justify-end gap-3">
        {err && <p role="alert" className="mr-auto text-[12px] text-fail">{err}</p>}
        <button onClick={save} disabled={busy || !instruction.trim()} className="btn-primary">
          {busy ? "Saving…" : "Add seed"}
        </button>
      </div>
    </div>
  );
}
