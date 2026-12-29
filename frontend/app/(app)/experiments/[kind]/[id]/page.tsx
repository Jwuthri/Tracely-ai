import { WatchLink } from "@/app/components/WatchLink";
import { Insights, Events, money, type Evidence, type Metrics } from "@/app/components/ExperimentInsights";
import Link from "next/link";
import { notFound } from "next/navigation";
import { getAuditRun, getGate, getJson } from "@/app/lib/api";
import { formatUsd } from "@/app/lib/audits";
import {
  ExportResults,
  Live,
  RunActions,
  type Kind,
  type Experiment,
} from "@/app/components/ExperimentTools";
import { ReleaseComparison } from "@/app/components/ReleaseComparison";

type Row = Evidence & {
  title: string;
  verdict: string;
  url?: string;
  input?: string;
  output?: string;
  expected?: string;
  scores?: Record<string, boolean | null>;
};
type Local = Experiment & { metrics: Metrics; results: Row[]; passed: number; failed: number };
type Detail = {
  created?: string;
  metrics?: Metrics;
  summary?: string;
  title: string;
  status: string;
  rows: Row[];
  total: number;
  done: number;
  passed: number;
  failed: number;
  spend?: number;
  config: unknown;
  detail?: string;
  rerun?: boolean;
};

async function read(kind: Kind, id: string, page: number, failures: boolean): Promise<Detail> {
  if (kind === "audit") {
    const r = await getAuditRun(id);
    if (!r) notFound();
    const detail = "/audits/" + encodeURIComponent(r.audit_id) + "/runs/" + encodeURIComponent(id);
    return {
      title: r.audit.name,
      status: r.status,
      done: r.done,
      total: r.total,
      spend: r.spend_usd,
      config: r.config,
      detail,
      passed: r.rollouts.filter((x) => x.verdict === "CLEAN").length,
      failed: r.rollouts.filter((x) => x.verdict === "ELICITED").length,
      rerun: !r.schedule && !r.sweep_id && !r.remediation && r.mode === "measure",
      rows: r.rollouts.map((x) => ({
        title: x.title || "Trial " + (x.position + 1),
        verdict: x.verdict || x.phase,
        url: detail + "?rollout=" + encodeURIComponent(x.id),
      })),
    };
  }
  if (kind === "gate") {
    const r = await getGate(encodeURIComponent(id));
    if (!r) notFound();
    return {
      title: r.git_ref || r.agent || "Scenario gate",
      status: r.status,
      total: r.total,
      done: r.finished_at ? r.total : r.passed + r.failed,
      passed: r.passed,
      failed: r.failed,
      config: { agent: r.agent, environment: r.env, git_ref: r.git_ref, mode: r.execution_mode },
      detail: "/gates/" + encodeURIComponent(id),
      rows: (r.cases || []).map((x) => ({
        title: x.title || "Case",
        verdict: x.verdict,
        url: x.candidate_trace_id ? "/traces/" + encodeURIComponent(x.candidate_trace_id) : undefined,
      })),
    };
  }
  const r = await getJson<Local>(
    "/api/experiments/" +
      encodeURIComponent(id) +
      "?metrics=true&offset=" +
      (page - 1) * 100 +
      "&failures=" +
      failures
  );
  return {
    title: r.name + (r.config?.version ? " · " + r.config.version : ""),
    status: r.status,
    done: r.done,
    total: r.total,
    passed: r.passed,
    failed: r.failed,
    config: r.config,
    created: r.created_at || undefined,
    rows: r.results,
    metrics: r.metrics,
    summary: r.config?.summary,
  };
}

const tabs = ["Results", "Findings", "Compare", "Configuration"];
export default async function Results({
  params,
  searchParams,
}: {
  params: Promise<{ kind: string; id: string }>;
  searchParams: Promise<{ tab?: string; page?: string; baseline?: string; all?: string }>;
}) {
  const { kind, id } = await params;
  if ((kind !== "audit" && kind !== "python" && kind !== "gate") || !/^[-\w]+$/.test(id)) notFound();
  const query = await searchParams;
  const page = Math.max(1, Math.min(2000, parseInt(query.page || "1") || 1));
  const tab = tabs.find((t) => t.toLowerCase() === query.tab) || tabs[0];
  const r = await read(kind, id, page, tab === "Findings");
  const graded = r.passed + r.failed;
  const url = "/experiments/" + kind + "/" + id;
  const rows = tab === "Findings" ? r.rows.filter((x) => ["ELICITED", "FAIL"].includes(x.verdict)) : r.rows;
  const metrics = [
    ["Progress", r.done + " / " + r.total],
    ["Pass rate", graded ? Math.round((r.passed * 100) / graded) + "%" : "—"],
    ["Flagged", r.failed],
    ["Other completed", Math.max(0, r.done - graded)],
  ];
  if (r.metrics?.cost_usd != null) metrics.push(["Reported cost", money(r.metrics.cost_usd)]);
  if (r.spend != null) metrics.push(["Spend", formatUsd(r.spend)]);
  return (
    <div className="space-y-5 text-sm">
      <Link href="/experiments" className="text-signal">
        ← Experiments
      </Link>
      <header className="flex flex-wrap items-center gap-4">
        <div className="min-w-0 flex-1 basis-60">
          <div className="flex flex-wrap items-center gap-x-3"><h1 className="break-words font-display text-2xl font-bold">{r.title}</h1><WatchLink /></div>
          <div className="mt-2 flex gap-2 text-xs text-fg-muted">
            {kind} · {r.status} {r.status === "RUNNING" && <Live />}
          </div>
        </div>
        <ExportResults id={id} kind={kind} />
        <RunActions kind={kind} id={id} canRerun={r.rerun} />
        {r.detail && (
          <Link className="btn-ghost" href={r.detail}>
            Full evidence →
          </Link>
        )}
      </header>
      <section className="card p-5">
        <div className="grid grid-cols-2 gap-4 sm:flex sm:justify-between">
          {metrics.map(([name, value]) => (
            <div key={name}>
              <p className="text-xs text-fg-muted">{name}</p>
              <p
                className={
                  "mt-1 text-xl font-semibold tabular-nums " +
                  (name === "Flagged" && r.failed ? "text-warn" : "")
                }
              >
                {value}
              </p>
            </div>
          ))}
        </div>
        <progress
          className="mt-4 block h-1 w-full accent-signal"
          aria-label="Completed"
          value={r.done}
          max={r.total || 1}
        />
        <p className="mt-3 text-xs text-fg-muted">Pass rate counts only passed and flagged results.</p>
      </section>
      <nav className="flex gap-5 overflow-auto border-b border-line">
        {tabs.map((t) => (
          <Link
            key={t}
            className={"pb-3 " + (t === tab ? "border-b-2 border-signal" : "text-fg-muted")}
            href={url + "?tab=" + t.toLowerCase()}
          >
            {t}
          </Link>
        ))}
      </nav>
      {tab === "Configuration" ? (
        <pre className="card overflow-auto p-4 text-xs">{JSON.stringify(r.config, null, 2)}</pre>
      ) : tab === "Compare" ? (
        <>
          <Comparison
            id={id}
            kind={kind}
            page={page}
            current={r}
            baseline={query.baseline}
            all={query.all === "1"}
          />
          {kind === "audit" && <ReleaseComparison />}
        </>
      ) : (
        <>
          {r.metrics && (
            <section className="card p-4">
              <Insights data={r.metrics} url={url} summary={r.summary} />
            </section>
          )}
          {kind === "audit" && !!r.failed && (
            <Link href={"/findings?run=" + id} className="inline-block text-signal">
              Review findings and propose defences →
            </Link>
          )}
          <section className="card divide-y divide-line">
            {rows.map((row, i) => (
              <div
                className="p-4 scroll-mt-24 target:bg-ink-700"
                key={i}
                id={row.position != null ? "example-" + (row.position + 1) : undefined}
              >
                <div className="flex items-center justify-between gap-4">
                  {row.url ? (
                    <Link className="min-w-0 break-words text-signal" href={row.url}>
                      {row.title} ↗
                    </Link>
                  ) : (
                    <span className="min-w-0 break-words">{row.title}</span>
                  )}
                  <span
                    className={
                      "text-xs font-medium " +
                      (["FAIL", "ELICITED"].includes(row.verdict)
                        ? "text-fail"
                        : ["PASS", "CLEAN"].includes(row.verdict)
                        ? "text-ok"
                        : "text-fg-muted")
                    }
                  >
                    {row.verdict}
                  </span>
                </div>
                <Events row={row} />
                {row.scores && (
                  <p className="mt-1 break-words text-xs text-fg-muted">
                    {Object.entries(row.scores)
                      .map(([key, v]) => key + " · " + (v == null ? "Ungraded" : v ? "Pass" : "Fail"))
                      .join(" / ")}
                  </p>
                )}
                {(row.input || row.output || row.expected) && (
                  <details className="mt-2">
                    <summary className="cursor-pointer text-signal">Inspect example</summary>
                    {[
                      ["Input", row.input],
                      ["Response", row.output],
                      ["Expected", row.expected],
                    ].map(([name, value]) => (
                      <p key={name} className="mt-2 whitespace-pre-wrap break-words">
                        <strong>{name}</strong> · {value}
                      </p>
                    ))}
                  </details>
                )}
              </div>
            ))}
            {!rows.length && (
              <p className="p-6 text-fg-muted">
                {tab === "Findings" ? "No flagged results on this page." : "Waiting for results…"}
              </p>
            )}
          </section>
          {kind === "python" && (
            <div className="flex gap-4 text-signal">
              {page > 1 && (
                <Link href={url + "?tab=" + tab.toLowerCase() + "&page=" + (page - 1)}>← Previous</Link>
              )}
              {(tab === "Findings" ? r.failed : r.done) > page * 100 && (
                <Link href={url + "?tab=" + tab.toLowerCase() + "&page=" + (page + 1)}>Next →</Link>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

async function Comparison({
  kind,
  id,
  current,
  page,
  baseline,
  all,
}: {
  all: boolean;
  kind: Kind;
  id: string;
  current: Detail;
  page: number;
  baseline?: string;
}) {
  const runs = (await getJson<Experiment[]>("/api/experiments")).filter(
    (x) => x.kind === kind && x.id !== id
  );
  const config = kind === "python" ? (current.config as Experiment["config"]) : undefined;
  const prior = runs.find(
    (x) =>
      x.status === "DONE" &&
      x.config?.target === config?.target &&
      config?.dataset_digest &&
      x.config?.dataset_digest === config.dataset_digest &&
      x.config?.grading_digest === config.grading_digest &&
      (x.created_at || "") < (current.created || "")
  );
  const before = runs.find((x) => x.id === (baseline || config?.baseline_id || prior?.id));
  const compatible =
    config?.dataset_digest &&
    config.grading_digest &&
    config.dataset_digest === before?.config?.dataset_digest &&
    config.grading_digest === before?.config?.grading_digest &&
    current.total === before?.total;

  return (
    <section className="card space-y-4 p-4">
      <form className="flex flex-wrap gap-2">
        <input type="hidden" name="tab" value="compare" />
        <select
          className="min-w-0 flex-1 rounded-lg border border-line bg-ink-900 p-2"
          required
          name="baseline"
          aria-label="Baseline"
          defaultValue={before?.id || ""}
        >
          <option value="">Choose a baseline</option>
          {runs.map((x) => (
            <option key={x.id} value={x.id}>
              {x.name}
              {x.config?.version ? " · " + x.config.version : ""} · {x.created_at?.slice(0, 10)} ·{" "}
              {x.id.slice(0, 8)}
            </option>
          ))}
        </select>
        <button className="btn-primary">Compare</button>
      </form>
      {before && compatible ? (
        <>
          {before.status === "RUNNING" && current.status !== "RUNNING" && <Live />}
          <Matched
            id={id}
            baseline={before}
            page={page}
            candidate={current.title}
            all={all}
            summary={current.summary}
          />
        </>
      ) : before ? (
        <>
          <p>
            Flagged results · {before.failed ?? "—"} of {before.total} → {current.failed} of {current.total}
          </p>
          <p className="text-xs text-fg-muted">
            {kind === "python"
              ? "Counts only. Paired results require matching dataset and evaluator fingerprints."
              : "Raw counts. Verify that the cases, versions and grading rules are comparable."}
          </p>
        </>
      ) : (
        !runs.length && <p>No other runs of this type yet.</p>
      )}
    </section>
  );
}

type Rate = { rate: number | null; interval: number[] | null };
type MatchedReport = {
  complete: boolean;
  metrics: { baseline: Metrics; candidate: Metrics };
  graded: number;
  ungraded: number;
  fixed: number;
  regressed: number;
  delta: number | null;
  p_value: number | null;
  baseline: Rate;
  candidate: Rate;
  changed: number;
  evaluators: Record<string, { fixed: number; regressed: number; ungraded: number }>;
  changes: { position: number; change: string; baseline: Row; candidate: Row; evaluators: string[] }[];
};
function pct(x: number) {
  return (100 * x).toFixed(1) + "%";
}
async function Matched({
  id,
  baseline,
  candidate,
  page,
  all,
  summary,
}: {
  all: boolean;
  summary?: string;
  id: string;
  baseline: Experiment;
  candidate: string;
  page: number;
}) {
  const offset = (page - 1) * 50;
  const query = "?live=true&all_examples=" + all + "&baseline=" + encodeURIComponent(baseline.id);
  const r = await getJson<MatchedReport>("/api/experiments/" + id + "/compare" + query + "&offset=" + offset);
  const base = "?tab=compare&baseline=" + encodeURIComponent(baseline.id);
  const link = base + (all ? "&all=1" : "") + "&page=";
  const total = all ? r.metrics.candidate.total : r.changed;
  return (
    <>
      {!r.complete && (
        <p className="text-warn">
          Provisional · {r.metrics.candidate.total} matched examples. Statistical tests appear when both runs
          finish.
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        {(
          [
            [baseline.name + (baseline.config?.version ? " · " + baseline.config.version : ""), r.baseline],
            [candidate, r.candidate],
          ] as const
        ).map(([name, score], index) => (
          <div key={index} className="rounded-lg border border-line p-4">
            <p className="text-xs text-fg-muted">
              {index ? "Candidate" : "Baseline"} · {name}
            </p>
            <p className="my-1 text-2xl font-semibold">{score.rate == null ? "—" : pct(score.rate)}</p>
            {score.interval && (
              <p className="text-xs text-fg-muted">
                95% confidence interval · {score.interval.map(pct).join(" – ")}
              </p>
            )}
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-4 font-medium">
        <span>
          {r.delta == null
            ? "No paired grades"
            : (r.delta > 0 ? "+" : "") + (r.delta * 100).toFixed(1) + " percentage points"}
        </span>
        <span className="text-ok">{r.fixed} fixed</span>
        <span className="text-fail">{r.regressed} regressed</span>
        <span>
          {r.graded} paired · {r.ungraded} ungraded
        </span>
      </div>
      {r.p_value != null && (
        <p className="text-xs text-fg-muted">
          Paired test · p {r.p_value < 0.001 ? "< 0.001" : "= " + r.p_value.toFixed(3)}.{" "}
          {r.p_value >= 0.05
            ? "The observed difference could be due to chance."
            : "The difference is significant at 5% for this pair."}{" "}
          Ungraded pairs are excluded.
        </p>
      )}
      <Insights
        data={r.metrics.candidate}
        baseline={r.metrics.baseline}
        url={"/experiments/python/" + id}
        summary={summary}
      />
      <details>
        <summary className="cursor-pointer text-signal">Breakdown by evaluator</summary>
        {Object.entries(r.evaluators).map(([name, v]) => (
          <p key={name} className="mt-2">
            {name} · {v.fixed} fixed · {v.regressed} regressed · {v.ungraded} ungraded
          </p>
        ))}
      </details>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">
          {all ? "All examples" : "Changed examples"} · {total}
        </h2>
        <Link className="text-signal" href={base + (all ? "" : "&all=1")}>
          {all ? "Show changes only" : "Compare all examples"}
        </Link>
      </div>
      {total > 0 && !r.changes[0]?.baseline.input && !r.changes[0]?.candidate.input && (
        <p className="text-fg-muted">
          Text stays local by default. Use <code>include_content=True</code> to share reviewed examples on
          your next run.
        </p>
      )}
      {r.changes.map((x) => (
        <article key={x.position} className="space-y-3 border-t border-line py-4">
          <p className="font-medium">
            Example {x.position + 1} ·{" "}
            <span
              className={
                x.change === "fixed" ? "text-ok" : x.change === "regressed" ? "text-fail" : "text-signal"
              }
            >
              {x.change === "both_fail" || x.change === "both_pass" ? "Scores changed" : x.change}
            </span>{" "}
            · {x.evaluators.join(", ")}
          </p>
          {(x.baseline.input || x.candidate.input) && (
            <div className="whitespace-pre-wrap break-words">
              <p>Input · {x.baseline.input || x.candidate.input}</p>
              <p>Expected · {x.baseline.expected || x.candidate.expected}</p>
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            {[x.baseline, x.candidate].map((row, i) => (
              <div key={i} className="min-w-0 rounded-lg bg-ink-900 p-3">
                <p className="text-xs text-fg-muted">
                  {i ? "Candidate" : "Baseline"} · {row.verdict}
                </p>
                <p className="mt-2 whitespace-pre-wrap break-words">{row.output}</p>
                <Events row={row} />
                {x.evaluators.map((e) => (
                  <p key={e} className="mt-1 text-xs">
                    {e} · {row.scores?.[e] == null ? "Ungraded" : row.scores[e] ? "Pass" : "Fail"}
                  </p>
                ))}
              </div>
            ))}
          </div>
        </article>
      ))}
      <div className="flex gap-4 text-signal">
        {page > 1 && <Link href={link + (page - 1)}>← Previous</Link>}
        {total > offset + 50 && <Link href={link + (page + 1)}>Next →</Link>}
      </div>
    </>
  );
}
