"use client";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { errorDetail } from "@/app/lib/apiError";
import { show, type DatasetVersion } from "@/app/lib/datasets";
import {
  columnStats, EFFORTS, promptHref, variables, type Cell, type PlaygroundRun, type PromptMessage,
  type PromptSettings, type PromptSnapshot, type PromptSummary, type Quote, type Variant,
} from "@/app/lib/prompts";
import { fmtUsd } from "@/app/lib/usage";
import { fmtMs } from "./trace-table/format";

const MAX_COLUMNS = 6; // domain/prompts.py MAX_VARIANTS
const MAX_ROWS = 100; // domain/prompts.py MAX_ROWS
type Column = Omit<Variant, "tools"> & { key: number; tools: string };
type Model = { id: string; label: string };

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, body === undefined ? { cache: "no-store" } : { method: "POST", body: JSON.stringify(body) });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(errorDetail(data, `The server answered HTTP ${res.status}.`));
  return data as T;
}
const message = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong. Try again.");

let nextKey = 0;
const toColumn = (v: Variant): Column => ({
  ...v, key: nextKey++, tools: v.tools.length ? JSON.stringify(v.tools, null, 2) : "",
});
function toVariant({ key: _, tools, ...rest }: Column): Variant {
  return { ...rest, tools: tools.trim() ? JSON.parse(tools) : [] };
}
function toolsError(tools: string): string {
  if (!tools.trim()) return "";
  try {
    return Array.isArray(JSON.parse(tools)) ? "" : "Tools must be a JSON list.";
  } catch {
    return "Tools are not valid JSON.";
  }
}
const origin = (v: Pick<Variant, "prompt_name" | "prompt_version">) =>
  v.prompt_name && v.prompt_version ? `${v.prompt_name} v${v.prompt_version}` : "Draft";

export function PromptPlayground({ columns: given, run: givenRun, notice, prompts: saved, datasets, models, defaultModel }: {
  columns: Variant[];
  run: PlaygroundRun | null;
  notice: string;
  prompts: PromptSummary[];
  datasets: DatasetVersion[];
  models: Model[];
  defaultModel: string;
}) {
  const [columns, setColumns] = useState<Column[]>(() =>
    (given.length
      ? given
      : [{
          model: defaultModel, settings: {}, tools: [],
          messages: [
            { role: "system" as const, content: "You are a helpful assistant." },
            { role: "user" as const, content: "{{input}}" },
          ],
        }]
    ).map(toColumn)
  );
  const [prompts, setPrompts] = useState(saved);
  const [source, setSource] = useState<"typed" | "dataset">(givenRun?.dataset ? "dataset" : "typed");
  const [rows, setRows] = useState<Record<string, string>[]>(() => {
    const typed = givenRun && !givenRun.dataset ? givenRun.rows.map((r) => r.input as Record<string, unknown>) : [{}];
    return typed.map((r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, show(v)])));
  });
  const [dataset, setDataset] = useState(givenRun?.dataset?.name ?? datasets[0]?.name ?? "");
  const [limit, setLimit] = useState(givenRun?.dataset ? givenRun.rows.length : 20);
  const [check, setCheck] = useState<PlaygroundRun["check"]>(givenRun?.check ?? "none");
  const [budget, setBudget] = useState(givenRun?.budget_usd ?? 1);
  const [run, setRun] = useState(givenRun);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");

  const edit = (key: number, change: Partial<Column>) =>
    setColumns((all) => all.map((c) => (c.key === key ? { ...c, ...change } : c)));
  const names = useMemo(() => [...new Set(columns.flatMap((c) => variables(c.messages)))], [columns]);
  const grid = useMemo(() => {
    if (columns.some((c) => toolsError(c.tools))) return null;
    return JSON.stringify({
      variants: columns.map(toVariant),
      ...(source === "dataset"
        ? { dataset: { name: dataset, limit }, check }
        : { rows: rows.map((r) => Object.fromEntries(names.map((n) => [n, r[n] ?? ""]))) }),
      budget_usd: budget,
    });
  }, [columns, source, dataset, limit, check, rows, names, budget]);

  // The estimate belongs to one exact grid: an edit hides it until the new one is priced.
  const [quote, setQuote] = useState<{ grid: string; quote?: Quote; error?: string } | null>(null);
  useEffect(() => {
    if (!grid || (source === "dataset" && !dataset)) return;
    let live = true;
    const timer = setTimeout(() => {
      call<Quote>("/api/prompt-playground/estimate", JSON.parse(grid)).then(
        (q) => live && setQuote({ grid, quote: q }),
        (e) => live && setQuote({ grid, error: message(e) })
      );
    }, 600);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [grid, source, dataset]);
  const current = quote && quote.grid === grid ? quote : null;
  const problem = current?.error || current?.quote?.problem || "";
  const running = run?.status === "RUNNING";

  async function start() {
    if (!grid) return;
    setStarting(true);
    setError("");
    try {
      const { id } = await call<{ id: string }>("/api/prompt-playground/runs", JSON.parse(grid));
      setRun(await call<PlaygroundRun>("/api/prompt-playground/runs/" + id));
      // Not `router.replace`: the page would reload and drop the columns being edited.
      window.history.replaceState(null, "", "/prompts/playground?run=" + id);
    } catch (e) {
      setError(message(e));
    } finally {
      setStarting(false);
    }
  }

  return (
    <div className="space-y-5">
      {notice && <p role="status" className="card border-warn/40 p-3 text-warn">{notice}</p>}
      <div className="grid auto-cols-[minmax(min(340px,85vw),1fr)] grid-flow-col gap-4 overflow-x-auto pb-2">
        {columns.map((column, i) => (
          <ColumnEditor
            key={column.key}
            index={i + 1}
            column={column}
            models={models}
            prompts={prompts}
            onChange={(change) => edit(column.key, change)}
            onSaved={(name, version) => {
              edit(column.key, { prompt_name: name, prompt_version: version });
              setPrompts((all) => [
                { labels: {}, ...all.find((p) => p.name === name), name, version, updated_at: new Date().toISOString() },
                ...all.filter((p) => p.name !== name),
              ]);
            }}
            onCopy={columns.length < MAX_COLUMNS ? () => setColumns((all) => {
              const at = all.findIndex((c) => c.key === column.key);
              return [...all.slice(0, at + 1), { ...column, key: nextKey++ }, ...all.slice(at + 1)];
            }) : undefined}
            onRemove={columns.length > 1 ? () => setColumns((all) => all.filter((c) => c.key !== column.key)) : undefined}
          />
        ))}
      </div>

      <section className="card divide-y divide-line">
        <header className="flex flex-wrap items-center gap-3 p-4">
          <h2 className="mr-auto text-base font-semibold">Inputs</h2>
          <div className="flex rounded-lg border border-line bg-ink-900 p-1" role="group" aria-label="Where inputs come from">
            {(["typed", "dataset"] as const).map((s) => (
              <button
                key={s}
                aria-pressed={source === s}
                onClick={() => setSource(s)}
                className="rounded-md px-3 py-1 text-fg-muted hover:text-fg aria-pressed:bg-ink-700 aria-pressed:text-fg"
              >
                {s === "typed" ? "Typed" : "Dataset"}
              </button>
            ))}
          </div>
        </header>
        {source === "typed" ? (
          <div className="space-y-3 p-4">
            {!names.length && (
              <p className="text-fg-muted">
                These messages have no variables, so they run as they are. Write <code>{"{{input}}"}</code> in a message
                to add one.
              </p>
            )}
            {names.length > 0 && rows.map((row, i) => (
              <div key={i} className="flex gap-3">
                <span className="w-5 shrink-0 pt-7 text-right text-xs text-fg-faint">{i + 1}</span>
                <div className="grid min-w-0 flex-1 gap-3 sm:grid-cols-[repeat(auto-fit,minmax(200px,1fr))]">
                  {names.map((name) => (
                    <label key={name} className="text-xs text-fg-muted">
                      {name}
                      <textarea
                        className="input mt-1 block"
                        rows={2}
                        value={row[name] ?? ""}
                        onChange={(e) => setRows((all) => all.map((r, j) => (j === i ? { ...r, [name]: e.target.value } : r)))}
                      />
                    </label>
                  ))}
                </div>
                {rows.length > 1 && (
                  <button
                    className="self-start pt-7 text-fg-faint hover:text-fail"
                    aria-label={`Remove input ${i + 1}`}
                    onClick={() => setRows((all) => all.filter((_, j) => j !== i))}
                  >
                    ×
                  </button>
                )}
              </div>
            ))}
            {names.length > 0 && rows.length < MAX_ROWS && (
              <button className="btn-ghost" onClick={() => setRows((all) => [...all, {}])}>
                + Input
              </button>
            )}
          </div>
        ) : datasets.length ? (
          <div className="flex flex-wrap items-end gap-4 p-4">
            <label className="text-xs text-fg-muted">
              Dataset
              <select className="input mt-1 block !w-56" value={dataset} onChange={(e) => setDataset(e.target.value)}>
                {datasets.map((d) => (
                  <option key={d.name} value={d.name}>
                    {d.name} · v{d.version} · {d.size} rows
                  </option>
                ))}
              </select>
            </label>
            <NumberField label="Rows to run" value={limit} min={1} max={MAX_ROWS} step={1} onChange={(n) => setLimit(n ?? 20)} />
            <label className="text-xs text-fg-muted">
              Check the output
              <select
                className="input mt-1 block !w-56"
                value={check}
                onChange={(e) => setCheck(e.target.value as PlaygroundRun["check"])}
              >
                <option value="none">No check</option>
                <option value="exact">Equals the expected answer</option>
                <option value="contains">Contains the expected answer</option>
              </select>
            </label>
            <p className="basis-full text-xs text-fg-muted">
              <code>{"{{input}}"}</code> is the row&apos;s input. If the input has fields, each one is a variable too.
              Checks ignore case and spacing.
            </p>
          </div>
        ) : (
          <p className="p-4 text-fg-muted">
            No datasets yet. <Link className="text-signal" href="/datasets?new=1">Create one</Link>, or type inputs.
          </p>
        )}
        <footer className="flex flex-wrap items-end gap-4 p-4">
          <NumberField label="Budget (USD)" value={budget} min={0.01} max={10} step={0.01} onChange={(n) => setBudget(n ?? 1)} />
          <p className="min-w-0 flex-1 basis-60 py-2" aria-live="polite">
            {problem ? (
              <span className="text-warn">
                {problem}{" "}
                {/API keys/.test(problem) && <Link className="text-signal" href="/settings/api-keys">Add a key →</Link>}
              </span>
            ) : current?.quote ? (
              <span className="text-fg-muted">
                {current.quote.cells} {current.quote.cells === 1 ? "call" : "calls"}, at most{" "}
                {fmtUsd(current.quote.estimated_usd ?? 0)}
              </span>
            ) : (
              <span className="text-fg-faint">{grid ? "Estimating the cost…" : "Fix the tools JSON first."}</span>
            )}
          </p>
          {running ? (
            <button
              className="btn-danger"
              onClick={() => call(`/api/prompt-playground/runs/${run.id}/cancel`, {}).catch((e) => setError(message(e)))}
            >
              Stop
            </button>
          ) : (
            <button className="btn-primary" disabled={starting || !current?.quote || !!problem} onClick={start}>
              {starting ? "Starting…" : "Run"}
            </button>
          )}
        </footer>
        {error && <p role="alert" className="p-4 text-fail">{error}</p>}
      </section>

      {run && <Results run={run} onChange={setRun} />}
    </div>
  );
}

function NumberField({ label, value, onChange, ...bounds }: {
  label: string;
  value: number | undefined;
  onChange: (n: number | undefined) => void;
  min?: number;
  max?: number;
  step?: number | "any";
}) {
  // The text is kept apart from the number so that "0." survives while it is being typed.
  const [draft, setDraft] = useState(value === undefined ? "" : String(value));
  return (
    <label className="text-xs text-fg-muted">
      {label}
      <input
        type="number"
        className="input mt-1 block !w-28"
        value={draft}
        {...bounds}
        onChange={(e) => {
          setDraft(e.target.value);
          onChange(e.target.value === "" ? undefined : Number(e.target.value));
        }}
      />
    </label>
  );
}

function ColumnEditor({ index, column, models, prompts, onChange, onSaved, onCopy, onRemove }: {
  index: number;
  column: Column;
  models: Model[];
  prompts: PromptSummary[];
  onChange: (change: Partial<Column>) => void;
  onSaved: (name: string, version: number) => void;
  onCopy?: () => void;
  onRemove?: () => void;
}) {
  const [error, setError] = useState("");
  const [loads, setLoads] = useState(0);
  const source = prompts.find((p) => p.name === column.prompt_name);
  const setMessage = (i: number, change: Partial<PromptMessage>) =>
    onChange({ messages: column.messages.map((m, j) => (j === i ? { ...m, ...change } : m)) });
  const set = (change: PromptSettings) => {
    const settings = Object.entries({ ...column.settings, ...change }).filter(([, v]) => v !== undefined && v !== "");
    onChange({ settings: Object.fromEntries(settings) });
  };

  async function load(name: string, version: number) {
    setError("");
    try {
      const s = await call<PromptSnapshot>(`/api/prompts/${encodeURIComponent(name)}?version=${version}`);
      onChange({
        messages: s.messages, model: s.model || column.model, settings: s.settings,
        tools: s.tools.length ? JSON.stringify(s.tools, null, 2) : "", prompt_name: name, prompt_version: version,
      });
      setLoads((n) => n + 1);
    } catch (e) {
      setError(message(e));
    }
  }

  return (
    <section aria-label={`Column ${index}`} className="card flex min-w-0 flex-col divide-y divide-line">
      <header className="flex flex-wrap items-center gap-2 p-3">
        <select
          className="input !w-auto min-w-32 flex-1 py-1.5"
          aria-label="Saved prompt"
          value={source?.name ?? ""}
          onChange={(e) => {
            const p = prompts.find((x) => x.name === e.target.value);
            if (p) void load(p.name, p.version);
            else onChange({ prompt_name: null, prompt_version: null });
          }}
        >
          <option value="">Draft</option>
          {prompts.map((p) => <option key={p.name}>{p.name}</option>)}
        </select>
        {source && (
          <select
            className="input !w-auto py-1.5"
            aria-label="Version"
            value={column.prompt_version ?? ""}
            onChange={(e) => load(source.name, Number(e.target.value))}
          >
            {Array.from({ length: source.version }, (_, i) => source.version - i).map((v) => (
              <option key={v} value={v}>
                v{v}{Object.keys(source.labels).filter((l) => source.labels[l] === v).map((l) => " · " + l).join("")}
              </option>
            ))}
          </select>
        )}
        {onCopy && <button className="btn-ghost" onClick={onCopy}>Duplicate</button>}
        {onRemove && (
          <button className="btn-ghost" aria-label={`Remove column ${index}`} onClick={onRemove}>×</button>
        )}
      </header>
      <div className="p-3">
        <select className="input" aria-label="Model" value={column.model} onChange={(e) => onChange({ model: e.target.value })}>
          {!models.some((m) => m.id === column.model) && (
            <option value={column.model}>{column.model ? `${column.model} (not in the model list)` : "Choose a model"}</option>
          )}
          {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
        </select>
      </div>
      <div className="flex-1 space-y-3 p-3">
        {column.messages.map((m, i) => (
          <div key={i}>
            <div className="mb-1 flex items-center justify-between">
              <select
                className="rounded bg-transparent text-xs text-fg-muted hover:text-fg"
                aria-label={`Role of message ${i + 1}`}
                value={m.role}
                onChange={(e) => setMessage(i, { role: e.target.value as PromptMessage["role"] })}
              >
                {["system", "developer", "user", "assistant", "tool"].map((r) => <option key={r}>{r}</option>)}
              </select>
              {column.messages.length > 1 && (
                <button
                  className="px-1 text-fg-faint hover:text-fail"
                  aria-label={`Remove message ${i + 1}`}
                  onClick={() => onChange({ messages: column.messages.filter((_, j) => j !== i) })}
                >
                  ×
                </button>
              )}
            </div>
            <textarea
              className="input leading-relaxed [field-sizing:content] max-h-96 min-h-16"
              aria-label={`Message ${i + 1}`}
              value={m.content ?? ""}
              onChange={(e) => setMessage(i, { content: e.target.value })}
            />
            {m.tool_calls && (
              <pre className="mt-1 max-h-40 overflow-auto rounded-lg bg-ink-900 p-2 text-[11px] text-fg-muted">
                {JSON.stringify(m.tool_calls, null, 2)}
              </pre>
            )}
          </div>
        ))}
        <button
          className="btn-ghost"
          onClick={() => onChange({
            messages: [
              ...column.messages,
              { role: column.messages.at(-1)?.role === "user" ? "assistant" : "user", content: "" },
            ],
          })}
        >
          + Message
        </button>
      </div>
      <details className="p-3">
        <summary className="cursor-pointer text-fg-muted hover:text-fg">
          Settings{Object.keys(column.settings).length > 0 && ` · ${Object.entries(column.settings).map(([k, v]) => `${k} ${v}`).join(", ")}`}
        </summary>
        <div key={loads} className="mt-3 flex flex-wrap gap-3">
          <NumberField label="Temperature" value={column.settings.temperature} min={0} max={2} step={0.1} onChange={(temperature) => set({ temperature })} />
          <NumberField label="Max output tokens" value={column.settings.max_tokens} min={1} max={16000} step={1} onChange={(max_tokens) => set({ max_tokens })} />
          <NumberField label="Top P" value={column.settings.top_p} min={0.01} max={1} step={0.01} onChange={(top_p) => set({ top_p })} />
          <NumberField label="Seed" value={column.settings.seed} step={1} onChange={(seed) => set({ seed })} />
          <label className="text-xs text-fg-muted">
            Reasoning effort
            <select className="input mt-1 block !w-28" value={column.settings.reasoning_effort ?? ""} onChange={(e) => set({ reasoning_effort: e.target.value })}>
              <option value="">Default</option>
              {EFFORTS.map((e) => <option key={e}>{e}</option>)}
            </select>
          </label>
        </div>
      </details>
      <details className="p-3">
        <summary className="cursor-pointer text-fg-muted hover:text-fg">
          Tools{column.tools.trim() && (toolsError(column.tools) ? " · invalid" : ` · ${JSON.parse(column.tools).length}`)}
        </summary>
        <p className="my-2 text-xs text-fg-muted">The model sees these tools and its calls are shown. Nothing runs them.</p>
        <textarea
          className="input font-mono"
          aria-label="Tools JSON"
          rows={8}
          placeholder={'[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]'}
          value={column.tools}
          onChange={(e) => onChange({ tools: e.target.value })}
        />
        {toolsError(column.tools) && <p className="mt-1 text-xs text-fail">{toolsError(column.tools)}</p>}
      </details>
      <SaveVersion column={column} prompts={prompts} onSaved={onSaved} />
      {error && <p role="alert" className="p-3 text-fail">{error}</p>}
    </section>
  );
}

function SaveVersion({ column, prompts, onSaved }: {
  column: Column;
  prompts: PromptSummary[];
  onSaved: (name: string, version: number) => void;
}) {
  const [name, setName] = useState(column.prompt_name ?? "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<{ name: string; version: number; created: boolean } | null>(null);
  useEffect(() => {
    if (column.prompt_name) setName(column.prompt_name);
  }, [column.prompt_name]);
  const newest = prompts.find((p) => p.name === name)?.version ?? 0;
  return (
    <form
      className="space-y-2 p-3"
      onSubmit={async (e) => {
        e.preventDefault();
        if (toolsError(column.tools)) return setError(toolsError(column.tools));
        setBusy(true);
        setError("");
        setDone(null);
        try {
          const { messages, model, settings, tools } = toVariant(column);
          const result = await call<{ name: string; version: number; created: boolean }>("/api/prompts", {
            name, note, messages, model, settings, tools, base_version: newest,
          });
          setDone(result);
          setNote("");
          onSaved(result.name, result.version);
        } catch (err) {
          setError(message(err));
        } finally {
          setBusy(false);
        }
      }}
    >
      <div className="flex gap-2">
        <input
          className="input min-w-0 flex-1"
          aria-label="Prompt name"
          placeholder="Prompt name"
          required
          maxLength={100}
          pattern="[A-Za-z0-9][A-Za-z0-9._\-]*"
          title="Letters, digits, dots, - and _"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <button className="btn-ghost shrink-0 py-2" disabled={busy || !name}>
          {busy ? "Saving…" : `Save as v${newest + 1}`}
        </button>
      </div>
      <input
        className="input"
        aria-label="What changed"
        placeholder="What changed (optional)"
        maxLength={500}
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />
      {done && (
        <p role="status" className="text-xs text-ok">
          {done.created ? "Saved " : "Nothing changed since "}
          <Link className="underline" href={promptHref(done.name, done.version)}>{done.name} v{done.version}</Link>
        </p>
      )}
      {error && <p role="alert" className="text-xs text-fail">{error}</p>}
    </form>
  );
}

const ENDED: Record<PlaygroundRun["status"], string> = {
  RUNNING: "", DONE: "Finished", CANCELLED: "Stopped", BUDGET: "Stopped at the budget", ERROR: "Failed",
};

function Results({ run, onChange }: { run: PlaygroundRun; onChange: (run: PlaygroundRun) => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const running = run.status === "RUNNING";
  const latest = useRef(onChange);
  latest.current = onChange;
  useEffect(() => {
    if (!running) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = () => {
      call<PlaygroundRun>("/api/prompt-playground/runs/" + run.id).then(
        (next) => {
          if (!live) return;
          setError("");
          latest.current(next);
          timer = setTimeout(poll, 1500);
        },
        (e) => {
          if (!live) return;
          setError(message(e));
          timer = setTimeout(poll, 5000);
        }
      );
    };
    timer = setTimeout(poll, 1000);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [run.id, running]);

  const cells = new Map(run.cells.map((c) => [c.position, c]));
  const width = run.variants.length;
  const saved = run.experiments ?? [];
  const compare = saved.length > 1
    ? `/experiments/python/${saved[1]}?tab=compare&baseline=${saved[0]}`
    : `/experiments/python/${saved[0]}`;
  return (
    <section className="card min-w-0" aria-label="Results">
      <header className="flex flex-wrap items-center gap-3 border-b border-line p-4">
        <div className="mr-auto">
          <h2 className="text-base font-semibold">Results</h2>
          <p className="text-xs text-fg-muted" aria-live="polite">
            {running ? "Running" : ENDED[run.status]} · {run.cells.length} of {run.total} calls · {fmtUsd(run.spend_usd)} spent
            {run.dataset && ` · ${run.dataset.name} v${run.dataset.version}`}
          </p>
        </div>
        {saved.length > 0 ? (
          <Link className="btn-primary" href={compare}>
            {saved.length > 1 ? "Compare experiments →" : "Open experiment →"}
          </Link>
        ) : run.dataset && run.status === "DONE" && (
          <form
            className="flex items-center gap-2"
            onSubmit={async (e) => {
              e.preventDefault();
              setSaving(true);
              setError("");
              try {
                const { experiments } = await call<{ experiments: string[] }>(
                  `/api/prompt-playground/runs/${run.id}/experiments`, { name }
                );
                onChange({ ...run, experiments });
              } catch (err) {
                setError(message(err));
              } finally {
                setSaving(false);
              }
            }}
          >
            <input
              className="input !w-48"
              aria-label="Experiment name"
              placeholder="Experiment name"
              required
              maxLength={200}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <button className="btn-primary" disabled={saving || !name.trim()}>
              {saving ? "Saving…" : "Save as experiment"}
            </button>
          </form>
        )}
        {run.error && <p className="w-full text-fail">{run.error}</p>}
        {error && <p role="alert" className="w-full text-fail">{error}</p>}
      </header>
      <div className="overflow-x-auto">
        <table className="w-full table-fixed border-collapse text-left align-top" style={{ minWidth: 200 + width * 280 }}>
          <thead>
            <tr className="border-b border-line align-top">
              <th scope="col" className="w-[200px] p-3 font-medium text-fg-muted">Input</th>
              {run.variants.map((v, i) => {
                const s = columnStats(run, i);
                return (
                  <th key={i} scope="col" className="p-3 font-normal">
                    <span className="block break-words font-semibold">{origin(v)}</span>
                    <span className="block break-words text-xs text-fg-muted">{v.model}</span>
                    {s.done > 0 && (
                      <span className="mt-1 block text-xs tabular-nums text-fg-muted">
                        {s.graded > 0 && <span className={s.passed === s.graded ? "text-ok" : "text-warn"}>{s.passed} of {s.graded} passed · </span>}
                        {s.latency_ms !== null && `${fmtMs(s.latency_ms)} average · ${s.tokens.toLocaleString()} tokens · ${fmtUsd(s.cost_usd)}`}
                        {s.failed > 0 && <span className="text-fail"> {s.failed} failed</span>}
                      </span>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {run.rows.map((row, r) => (
              <tr key={r} className="border-b border-line align-top last:border-0">
                <th scope="row" className="p-3 text-xs font-normal">
                  <span className="block max-h-60 overflow-auto whitespace-pre-wrap break-words">{inputText(row.input)}</span>
                  {run.check !== "none" && (
                    <span className="mt-2 block whitespace-pre-wrap break-words text-fg-muted">
                      Expected: {row.expected == null ? "—" : show(row.expected)}
                    </span>
                  )}
                </th>
                {run.variants.map((_, v) => (
                  <td key={v} className="p-3">
                    <Output cell={cells.get(r * width + v)} waiting={running} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** Typed inputs are stored as `{variable: value}`; a single variable needs no name. */
function inputText(input: unknown): string {
  const values = input && typeof input === "object" && !Array.isArray(input) ? Object.entries(input) : null;
  if (!values) return show(input);
  if (!values.length) return "No variables";
  return values.length === 1 ? show(values[0][1]) : values.map(([k, v]) => `${k}: ${show(v)}`).join("\n");
}

function Output({ cell, waiting }: { cell?: Cell; waiting: boolean }) {
  if (!cell) return <span className="text-fg-faint">{waiting ? "Waiting…" : "Not run"}</span>;
  if (cell.error) return <p className="whitespace-pre-wrap break-words text-fail">{cell.error}</p>;
  return (
    <div className="space-y-2">
      {cell.output && <p className="max-h-96 overflow-auto whitespace-pre-wrap break-words leading-relaxed">{cell.output}</p>}
      {!!cell.tool_calls?.length && (
        <pre className="max-h-60 overflow-auto rounded-lg bg-ink-900 p-2 text-[11px]">{JSON.stringify(cell.tool_calls, null, 2)}</pre>
      )}
      {!cell.output && !cell.tool_calls?.length && <p className="text-fg-faint">Empty answer</p>}
      <p className="text-xs tabular-nums text-fg-muted">
        {cell.passed != null && (
          <span className={cell.passed ? "text-ok" : "text-fail"}>{cell.passed ? "Passed" : "Failed"} · </span>
        )}
        {fmtMs(cell.latency_ms)} · {cell.input_tokens} in, {cell.output_tokens} out · {fmtUsd(cell.cost_usd ?? 0)}
        {cell.finish_reason === "length" && <span className="text-warn"> · cut off at the token limit</span>}
      </p>
    </div>
  );
}
