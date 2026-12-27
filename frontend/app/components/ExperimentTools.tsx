"use client";
import { useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { RefreshFindings } from "./AuditFinding";
import { CopyId } from "./CopyId";
import { TimeAgo } from "./TimeAgo";
import { formatUsd } from "@/app/lib/audits";

export function FindingsRefresh({ children }: { children: ReactNode }) {
  const router = useRouter();
  return <RefreshFindings.Provider value={() => router.refresh()}>{children}</RefreshFindings.Provider>;
}

export type Kind = "audit" | "gate" | "python";
export type Experiment = {
  kind: Kind;
  id: string;
  name: string;
  status: string;
  total: number;
  done: number;
  created_at: string | null;
  failed?: number | null;
  spend?: number;
  target?: string;
  config?: {
    target?: string;
    version?: string;
    dataset?: string;
    dataset_version?: number;
    dataset_digest?: string;
    grading_digest?: string;
    baseline_id?: string;
  };
};
export function Live() {
  const router = useRouter();
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible") router.refresh();
    };
    const timer = setInterval(refresh, 3000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [router]);
  return (
    <span className="inline-flex items-center gap-2 text-xs text-fg-muted">
      <span className="size-2 rounded-full bg-ok motion-safe:animate-pulse" />
      Live · every 3s
    </span>
  );
}

export function PythonCode({ code }: { code: string }) {
  return (
    <div className="space-y-3">
      <pre className="overflow-auto rounded-lg border border-line bg-ink-950 p-4 text-xs leading-6 text-fg">
        {code}
      </pre>
      <CopyId value={code} text="Copy Python" label="Python" className="text-signal" />
    </div>
  );
}

const starter = `import tracely_sdk as tr

data = tr.dataset("support", [
    {"input": " Refund ", "expected": "refund"},
    {"input": "ORDER", "expected": "order"},
])

@tr.evaluator
def correct(output, expected):
    return output == expected

trial = tr.experiment(
    name="Support routing",
    dataset=data,
    targets={"v1": str.lower, "v2": lambda text: text.strip().lower()},
    evaluators=[correct],
)
trial.run(on_start=lambda run: print(run.url, flush=True))
print(trial.compare()["fixed"], "fixed")
trial.open()`;

const kinds = { audit: "Audit", python: "Python", gate: "Gate" };
export function ExperimentList({ runs }: { runs: Experiment[] }) {
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const visible = runs.filter(
    (r) =>
      (!filter || r.kind === filter || r.status === filter) &&
      [r.name, r.target, r.config?.target, r.config?.dataset, r.config?.version, r.id]
        .join(" ")
        .toLowerCase()
        .includes(q.trim().toLowerCase())
  );
  return (
    <>
      <details className="card p-4 text-sm" open={!runs.length || undefined}>
        <summary className="cursor-pointer font-medium text-signal">Run from Python</summary>
        <div className="mt-4 space-y-3 text-fg-muted">
          <p>
            Install <code>tracely-ai</code>. Set <code>TRACELY_API</code> to the backend,{" "}
            <code>TRACELY_UI_URL</code> to this app and <code>TRACELY_KEY</code> to a{" "}
            <Link className="text-signal" href="/settings/api-keys">
              key with read and publish access
            </Link>
            .
          </p>
          <p>
            The example runs on your machine and reports grades here. Input and output text stay local by
            default.
          </p>
          <PythonCode code={starter} />
        </div>
      </details>
      <section className="card divide-y divide-line text-sm">
        <header className="flex flex-wrap items-center gap-2 p-4">
          <input
            className="min-w-0 flex-1 basis-48 rounded-lg border border-line bg-ink-900 px-3 py-2"
            type="search"
            aria-label="Search experiments"
            placeholder="Search runs, models or versions"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <select
            className="rounded-lg border border-line bg-ink-900 px-3 py-2"
            aria-label="Experiment filter"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="">All runs</option>
            <option value="RUNNING">Running</option>
            {Object.entries(kinds).map(([k, name]) => (
              <option key={k} value={k}>
                {name}
              </option>
            ))}
          </select>
          <Live />
        </header>
        {visible.map((r) => (
          <Link
            key={r.kind + r.id}
            href={"/experiments/" + r.kind + "/" + encodeURIComponent(r.id)}
            className="flex flex-wrap items-center gap-4 p-4 hover:bg-ink-700/40"
          >
            <div className="min-w-0 flex-1 basis-60">
              <h3 className="truncate font-semibold">{r.name}</h3>
              <p className="mt-1 truncate text-xs text-fg-muted">
                {[kinds[r.kind], r.target || r.config?.target, r.config?.version, r.config?.dataset]
                  .filter(Boolean)
                  .join(" · ")}{" "}
                {r.created_at && (
                  <>
                    {" "}
                    · <TimeAgo ts={r.created_at} />
                  </>
                )}
              </p>
            </div>
            <div className="w-40">
              <p className="flex justify-between text-xs tabular-nums">
                <span className={r.status === "RUNNING" ? "text-signal" : "text-fg-muted"}>{r.status}</span>
                {r.done} / {r.total}
              </p>
              <progress
                aria-label="Completed examples"
                className="mt-2 block h-1 w-full accent-signal"
                value={r.done}
                max={r.total || 1}
              />
            </div>
            <div className="w-24 text-right text-xs tabular-nums">
              <p className={r.failed ? "text-warn" : "text-fg-muted"}>
                {r.failed == null ? "—" : r.failed + " flagged"}
              </p>
              {r.spend != null && <p className="text-fg-muted">{formatUsd(r.spend)}</p>}
            </div>
            <span className="text-signal">→</span>
          </Link>
        ))}
        {!visible.length && (
          <p className="p-8 text-center text-fg-muted">
            {runs.length
              ? "No matching experiments."
              : "Start your first run from Python or create an audit. Results will appear here."}
          </p>
        )}
        {!!runs.length && <footer className="p-3 text-xs text-fg-muted">Latest 100 runs of each type</footer>}
      </section>
    </>
  );
}

export function RunActions({ kind, id, canRerun = false }: { kind: Kind; id: string; canRerun?: boolean }) {
  const code =
    `from tracely_sdk import Tracely

with Tracely() as client:
    run = client.run(${JSON.stringify(id)}, kind="${kind}")
    print(run.url)
    for update in run.watch():
        print(update["status"])
    results = list(run.results())` +
    (canRerun
      ? `

    # Optional paid rerun using the current audit and original seed selection
    # repeat = client.audits.rerun(run.id)`
      : kind === "python"
      ? `

    # Supply your original local dataset, target function and evaluators to repeat
    # repeat = client.evals.rerun(run.id, dataset=dataset, target=target, evaluators=evaluators)`
      : "");
  return <CopyId value={code} label="Python" text="Copy Python" className="text-signal" />;
}

export function ExportResults({ id, kind }: { id: string; kind: Kind }) {
  return (
    <a
      className="text-signal hover:underline"
      download
      href={"/api/experiments/" + kind + "/" + encodeURIComponent(id) + "/export"}
    >
      Export JSON
    </a>
  );
}
