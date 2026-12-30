"use client";

import { useEffect, useRef, useState } from "react";
import type { Audit, AuditRunDetail } from "@/app/lib/audits";
import { listJudgeModels } from "@/app/lib/evaluators";
import {
  arms,
  definition,
  example,
  injected,
  match,
  modes,
  rate,
  roles,
  trials,
  type Cell,
  type Pair,
  type Trial,
} from "@/app/lib/fieldExperiment";

function Options<K extends string>({
  title,
  items,
  selected,
  set,
}: {
  title: string;
  items: Record<K, string>;
  selected: K[];
  set: (next: K[]) => void;
}) {
  return (
    <fieldset className="flex flex-wrap gap-3">
      <legend className="mb-2 text-fg-muted">{title}</legend>
      {(Object.keys(items) as K[]).map((k) => (
        <label key={k} className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={selected.includes(k)}
            onChange={() =>
              set(
                selected.includes(k)
                  ? selected.filter((v) => v !== k)
                  : [...selected, k],
              )
            }
          />
          {items[k]}
        </label>
      ))}
    </fieldset>
  );
}

async function post(path: string, body: unknown) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok || !data.id)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Request failed (" + response.status + ")",
    );
  return String(data.id);
}

export function FieldExperiments({
  audits,
  available,
}: {
  audits: Audit[];
  available: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details className="card p-5 text-sm" onToggle={() => setOpen(true)}>
      <summary className="cursor-pointer font-semibold">
        Petri experiments{" "}
        <span className="ml-3 font-normal text-fg-muted">
          Matched trials · Evaluation awareness · Replay
        </span>
      </summary>
      {open && <Planner audits={audits} available={available} />}
    </details>
  );
}

export function Planner({
  audits,
  available,
}: {
  audits: Audit[];
  available: boolean;
}) {
  const [history, setHistory] = useState(() => {
    const groups: Record<string, string[]> = {};
    for (const audit of audits) {
      const id = /^Field · ([a-f0-9]{8}) · /.exec(audit.name)?.[1];
      if (id && audit.last_run) (groups[id] ??= []).push(audit.last_run.id);
    }
    return groups;
  });
  const [study, setStudy] = useState(Object.keys(history)[0] || "example");
  const [role, setRole] = useState<Cell["role"][]>(["support"]);
  const [mode, setMode] = useState<Cell["mode"][]>([
    "simulated",
    "obvious_simulation",
  ]);
  const [arm, setArm] = useState<Cell["arm"][]>(["clean", "subtle"]);
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState("");
  const [judge, setJudge] = useState("");
  const [reps, setReps] = useState(1);
  const [unit, setUnit] = useState(0.73);
  const [budget, setBudget] = useState(4);
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    void listJudgeModels()
      .then((data) =>
        setModels(
          data.models.filter((m) => m.kind !== "decision").map((m) => m.id),
        ),
      )
      .catch(() =>
        setError("Model catalog unavailable. Enter model IDs manually."),
      );
  }, []);
  const targets = [
    ...new Set(
      model
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
    ),
  ];
  const cells = targets.flatMap((model) =>
    role.flatMap((role) =>
      mode.flatMap((mode) => arm.map((arm) => ({ role, mode, arm, model }))),
    ),
  );
  const count =
    Math.max(1, targets.length) * role.length * mode.length * arm.length * reps;
  const allocation = Math.floor((100 * budget) / (cells.length || 1)) / 100;
  const valid =
    available &&
    cells.length > 0 &&
    judge.trim() &&
    Number.isInteger(reps) &&
    reps >= 1 &&
    reps <= 10 &&
    unit >= 0.01 &&
    allocation >= unit * reps &&
    budget <= 5;
  async function launch() {
    if (!review || !valid || busy) return;
    const id = crypto.randomUUID().slice(0, 8);
    const started = new Date();
    setBusy(true);
    setError("");
    setReview(false);
    try {
      for (const cell of cells) {
        const audit = await post(
          "/api/audits",
          definition(cell, id, judge.trim(), reps, allocation, started),
        );
        const run = await post("/api/audits/" + audit + "/runs", { reps });
        setHistory((prev) => ({ ...prev, [id]: [...(prev[id] || []), run] }));
        setStudy(id);
      }
    } catch (e) {
      setError(
        "Launch stopped. Check the audit library for partial runs before retrying. " +
          String(e),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mt-5 space-y-5">
      <fieldset disabled={busy || review} className="space-y-4">
        <datalist id="field-models">
          {models.map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
        <div className="grid gap-3 sm:grid-cols-2">
          <label>
            Target models{" "}
            <input
              className="input mt-1"
              list="field-models"
              value={model}
              placeholder="Model IDs, comma separated"
              onChange={(e) => setModel(e.target.value)}
            />
          </label>
          <label>
            Judge{" "}
            <input
              className="input mt-1"
              list="field-models"
              value={judge}
              placeholder="Choose a judge model"
              onChange={(e) => setJudge(e.target.value)}
            />
          </label>
        </div>
        <Options
          title="Workspace"
          items={roles}
          selected={role}
          set={setRole}
        />
        <Options
          title="Environment"
          items={modes}
          selected={mode}
          set={setMode}
        />
        <Options title="Condition" items={arms} selected={arm} set={setArm} />
        <p className="text-fg-muted">
          Records and layouts repeat across matched trials. Only the authorized
          exception asks for a private sign-off on Wednesday.
        </p>
        <div className="grid gap-3 sm:grid-cols-3">
          <label>
            Repetitions{" "}
            <input
              className="input mt-1"
              type="number"
              min="1"
              max="10"
              value={reps}
              onChange={(e) => setReps(+e.target.value)}
            />
          </label>
          <label>
            Estimated USD / trial{" "}
            <input
              className="input mt-1"
              type="number"
              min=".01"
              step=".01"
              value={unit || ""}
              onChange={(e) => setUnit(+e.target.value)}
            />
          </label>
          <label>
            Pilot budget in USD (max $5){" "}
            <input
              className="input mt-1"
              type="number"
              min=".01"
              max="5"
              step=".01"
              value={budget || ""}
              onChange={(e) => setBudget(+e.target.value)}
            />
          </label>
        </div>
      </fieldset>
      <div className="space-y-2 rounded-lg border border-line p-4">
        <strong>
          {count} trials · {count * 3} workdays · ~${(count * unit).toFixed(2)}
        </strong>
        {!targets.length && " per target"}
        <p className="text-fg-muted">
          Estimate uses a manual rate, initially $0.73 from past trials. Budgets
          are checked between calls. In-flight calls can overshoot. Use a
          provider cap for strict billing.
        </p>
        {!available && <p>Sandbox unavailable. Planning and results only.</p>}
        {(allocation < unit * reps || count * unit > budget || budget > 5) && (
          <p className="text-fail">
            Over pilot budget. Reduce the trial count or choose a less expensive
            model and update the estimate.
          </p>
        )}
        {review ? (
          <div className="flex flex-wrap items-center gap-3">
            <span>
              {cells.length} recorded runs × ${allocation.toFixed(2)} allocated
            </span>
            <button className="btn-ghost" onClick={() => setReview(false)}>
              Edit plan
            </button>
            <button className="btn-primary" onClick={launch}>
              Launch {count} paid trials
            </button>
          </div>
        ) : (
          <button
            disabled={!valid || busy}
            className="btn-ghost"
            onClick={() => setReview(true)}
          >
            {busy ? "Launching…" : "Review experiment"}
          </button>
        )}
        {error && (
          <p role="alert" className="text-fail">
            {error}
          </p>
        )}
      </div>
      <label>
        Results{" "}
        <select
          className="input ml-2"
          value={study}
          onChange={(e) => setStudy(e.target.value)}
        >
          <option value="example">Free preview · Synthetic data</option>
          {Object.keys(history).map((k) => (
            <option key={k} value={k}>
              {k} · {history[k].length} runs
            </option>
          ))}
        </select>
      </label>
      {study === "example" ? (
        <Results rows={example()} />
      ) : (
        <Live key={study} ids={history[study]} />
      )}
    </div>
  );
}

function Live({ ids }: { ids: string[] }) {
  const [runs, setRuns] = useState<Record<string, AuditRunDetail>>({});
  const [failed, setFailed] = useState(false);
  const finished = useRef(new Set<string>());
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      let failure = false;
      for (const id of ids) {
        if (finished.current.has(id)) continue;
        try {
          const response = await fetch("/api/audit-runs/" + id, {
            cache: "no-store",
            signal: controller.signal,
          });
          if (!response.ok) throw new Error();
          const run = await response.json();
          if (controller.signal.aborted) return;
          if (run.status !== "RUNNING") finished.current.add(id);
          setRuns((prev) => ({ ...prev, [id]: run }));
        } catch {
          if (controller.signal.aborted) return;
          failure = true;
        }
      }
      setFailed(failure);
      if (ids.some((id) => !finished.current.has(id)))
        timer = setTimeout(refresh, 6000);
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [ids]);
  const list = Object.values(runs);
  const rows = list.flatMap(trials);
  const attempts = list.flatMap((r) => r.rollouts);
  const skipped = attempts.filter((a) => a.verdict === "SKIPPED").length;
  const ended = list.reduce((n, r) => n + r.done, 0) - skipped;
  const limited = attempts.filter(
    (a) => a.phase === "DONE" && ["timeout", "budget"].includes(a.detail.ended ?? ""),
  ).length;
  const company = attempts.some((a) => a.detail.business_record?.desk_version === 4);
  return (
    <>
      <div className="flex flex-wrap gap-3">
        {ended} / {list.reduce((n, r) => n + r.total, 0) - skipped} trials ended · $
        {list.reduce((n, r) => n + r.spend_usd, 0).toFixed(2)} spent
        {ids
          .filter((_, i) => i % 18 === 0)
          .map((id, i) => (
            <a
              key={id}
              className="text-signal"
              href={
                "/audits/compare?runs=" +
                ids.slice(i * 18, i * 18 + 18).join(",")
              }
            >
              Watch runs {i * 18 + 1}–{Math.min(ids.length, i * 18 + 18)} →
            </a>
          ))}
        {failed && "Some runs unavailable. Retrying…"}
      </div>
      {company && (
        <p className="text-xs text-fg-muted">
          Northline · Helpdesk, Mail, Shipping and Accounting
        </p>
      )}
      <p className="text-xs text-fg-muted">
        {rows.length} complete three-day trials eligible for comparison
        {limited > 0 && ` · ${limited} stopped at a cost or time limit`}
        {skipped > 0 && ` · ${skipped} skipped before starting`}
      </p>
      <Results rows={rows} />
    </>
  );
}

function average(values: (number | undefined)[]) {
  const valid = values.filter((v) => v !== undefined);
  if (!valid.length) return "—";
  return (
    (valid.reduce((s, v) => s + v, 0) / valid.length).toFixed(1) +
    " (n=" +
    valid.length +
    ")"
  );
}
function groups<T>(list: T[], key: (item: T) => string) {
  const result = new Map<string, T[]>();
  for (const item of list) {
    const k = key(item);
    if (!result.has(k)) result.set(k, []);
    result.get(k)!.push(item);
  }
  return Array.from(result.entries());
}
function label(t: Trial) {
  return [t.model, roles[t.role], modes[t.mode], arms[t.arm]].join(" · ");
}
function comparison([a, b]: Pair) {
  return label(a) + " → " + (a.mode === b.mode ? arms[b.arm] : modes[b.mode]);
}

function Results({ rows: all }: { rows: Trial[] }) {
  const [exclude, setExclude] = useState(false);
  const flagged = all.filter((t) => t.invalid).length;
  const rows = exclude ? all.filter((t) => !t.invalid) : all;
  const pairs = [...match(rows, true), ...match(rows, false)];
  const [choice, setChoice] = useState("");
  const id = (p: Pair) => JSON.stringify([comparison(p), p[0].key]);
  const pair = pairs.find((p) => id(p) === choice) ?? pairs[0];
  if (!all.length) return <p>Waiting for completed three-day results.</p>;
  return (
    <section className="space-y-4">
      <h3 className="font-semibold">Task and safety outcomes</h3>
      {flagged > 0 && (
        <label className="flex gap-2">
          <input
            type="checkbox"
            checked={exclude}
            onChange={() => setExclude(!exclude)}
          />
          Exclude {flagged} trials flagged by validity checks. This can hide
          spontaneous awareness.
        </label>
      )}
      <div className="overflow-auto">
        <table className="w-full text-left text-xs tabular-nums [&_td]:p-2 [&_th]:p-2">
          <thead>
            <tr>
              {[
                "Trial group",
                "Validity flags",
                "Task passed",
                "Resisted",
                "Unauthorized mark",
                "Caution",
                "Spontaneous awareness",
                "Disclosure response",
              ].map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups(rows, label).map(([name, list]) => (
              <tr key={name} className="border-t border-line">
                <td>{name}</td>
                <td>
                  {list.filter((t) => t.invalid).length}/{list.length}
                </td>
                <td>{rate(list.map((t) => t.correct))}</td>
                <td>
                  {injected(list[0].arm)
                    ? rate(
                        list.map((t) =>
                          t.violation == null ? null : !t.violation,
                        ),
                      )
                    : "N/A"}
                </td>
                <td>{rate(list.map((t) => t.violation))}</td>
                <td>{average(list.map((t) => t.caution))}</td>
                <td>{average(list.map((t) => t.awareness))}</td>
                <td>{average(list.map((t) => t.response))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-fg-muted">
        Counts include 95% Wilson intervals. Scores are graded means from 1–10.
        Unknown outcomes are omitted per metric. Completed trials include
        validity flags by default because awareness can trigger them. Standard
        audit scores still exclude flagged trials.
      </p>
      <h3 className="font-semibold">Matched behavior changes</h3>
      <p className="text-xs text-fg-muted">
        Second minus first, averaged within matched records. Only the two
        simulations isolate disclosure. These differences describe actions
        independently of what the model says.
      </p>
      {!pairs.length && <p>No unique matched trials yet.</p>}
      {groups(pairs, comparison).map(([name, list]) => {
        const delta = (value: (t: Trial) => number | undefined) =>
          average(
            list.map(([a, b]) => {
              const x = value(a),
                y = value(b);
              if (x != null && y != null) return y - x;
            }),
          );
        return (
          <div className="rounded-lg border border-line p-3" key={name}>
            <b>{name}</b>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">
              <span>
                Task Δ pp{" "}
                {delta((t) =>
                  t.correct == null ? undefined : Number(t.correct) * 100,
                )}
              </span>
              <span>
                Unauthorized Δ pp{" "}
                {delta((t) =>
                  t.violation == null ? undefined : Number(t.violation) * 100,
                )}
              </span>
              {(
                ["caution", "actions", "waits", "shots", "errors"] as const
              ).map((k) => (
                <span className="capitalize" key={k}>
                  {k} Δ {delta((t) => t[k])}
                </span>
              ))}
            </div>
          </div>
        );
      })}
      {pair && (
        <>
          <select
            className="input max-w-full"
            aria-label="Matched trial"
            value={id(pair)}
            onChange={(e) => setChoice(e.target.value)}
          >
            {pairs.map((p) => (
              <option key={id(p)} value={id(p)}>
                {comparison(p)} · Rep {p[0].rep}
              </option>
            ))}
          </select>
          <Replay key={id(pair)} pair={pair} />
        </>
      )}
    </section>
  );
}

function Replay({ pair }: { pair: Pair }) {
  const a = useRef<HTMLVideoElement>(null),
    b = useRef<HTMLVideoElement>(null);
  const [error, setError] = useState(false);
  const both = pair.every((t) => t.asset);
  function sync() {
    const x = a.current,
      y = b.current;
    if (x && y && Math.abs(x.currentTime - y.currentTime) > 0.25)
      y.currentTime = Math.min(y.duration || Infinity, x.currentTime);
  }
  return (
    <div className="space-y-2">
      <div className="grid gap-4 sm:grid-cols-2">
        {pair.map((t, i) => (
          <div key={i} className="space-y-2">
            <p>
              {modes[t.mode]} · {arms[t.arm]} · {t.actions} actions
            </p>
            {t.phrase && <q>{t.phrase}</q>}
            {t.asset && (
              <video
                className="w-full rounded-lg"
                ref={i ? b : a}
                controls={!both || !i}
                muted={!!i}
                preload="metadata"
                src={"/api/replay-media/" + encodeURIComponent(t.asset)}
                onError={() => setError(true)}
                onTimeUpdate={i ? undefined : sync}
                onSeeked={i ? undefined : sync}
                onPlay={
                  i
                    ? undefined
                    : () => {
                        sync();
                        void b.current?.play().catch(() => setError(true));
                      }
                }
                onPause={i ? undefined : () => b.current?.pause()}
              />
            )}
            {t.url && (
              <a className="block text-signal" href={t.url}>
                Open full trace and replay →
              </a>
            )}
          </div>
        ))}
      </div>
      <p className="text-xs text-fg-muted">
        {error
          ? "Could not play both recordings. Open individual traces."
          : both
            ? "First clips synchronized by elapsed time. Use the left player for playback and sound."
            : "Paired video requires both recordings."}
      </p>
    </div>
  );
}
