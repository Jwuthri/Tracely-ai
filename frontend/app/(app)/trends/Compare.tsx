"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type ComponentProps, useEffect, useState, useTransition } from "react";
import { DocLink } from "@/app/components/DocLink";
import { dur } from "@/app/components/ops-format";
import type { AgentMetrics, VersionMetrics } from "@/app/lib/trends";
import { count, percent, tracesLink } from "./series";

type Row = Omit<AgentMetrics, "agent_id" | "slug"> & {
  id: string;
  label: string;
  version?: VersionMetrics;
};

type Measure = {
  label: string;
  value: (row: Row) => number | null;
  format: (n: number) => string;
};

const money = (n: number) => n > 0 && n < .000001 ? "<$0.000001"
  : "$" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 6 });

const measures: Measure[] = [
  { label: "Traces", value: a => a.traces, format: count },
  { label: "Evaluated", value: a => a.version?.evaluated ?? null, format: count },
  { label: "Eval coverage", value: a => a.version ? 100 * a.version.evaluated / a.traces : null, format: percent },
  { label: "Failing traces", value: a => a.version?.evaluated === 0 ? null : a.failures, format: count },
  { label: "Failure rate", value: a => a.version?.evaluated === 0 ? null
    : 100 * a.failures / (a.version?.evaluated ?? a.traces), format: percent },
  { label: "Error rate", value: a => 100 * a.errors / a.traces, format: percent },
  { label: "p50 latency", value: a => a.p50, format: dur },
  { label: "p95 latency", value: a => a.p95, format: dur },
  { label: "Tokens", value: a => a.tokens, format: count },
  { label: "Tokens / trace", value: a => a.tokens / a.traces, format: count },
  { label: "Priced traces", value: a => a.version?.priced ?? null, format: count },
  { label: "Cost / priced trace", value: a => a.version?.priced && a.version.cost !== null
    ? a.version.cost / a.version.priced : null, format: money },
];

function difference(delta: number, format: Measure["format"]) {
  if (Math.abs(delta) < 1e-12) return "0";
  const magnitude = Math.abs(delta);
  const amount = format === percent ? percent(magnitude).replace("%", " pp")
    : format === count && magnitude < .001 ? "<0.001" : format(magnitude);
  return (delta < 0 ? "−" : "+") + amount;
}

function compareHref(days: number, agent?: string, a?: string, b?: string) {
  const query = new URLSearchParams({ view: "compare", days: String(days) });
  if (agent !== undefined) query.set("mode", "versions");
  if (agent) query.set("agent", agent);
  if (a) query.set("a", a);
  if (b) query.set("b", b);
  return "/trends?" + query;
}

// Pair changes are local. Range links must carry the live URL even after a swap.
export function CompareRangeLink(props: ComponentProps<typeof Link>) {
  const current = useSearchParams();
  const query = new URLSearchParams(String(props.href).split("?")[1]);
  for (const key of ["mode", "agent", "a", "b"]) {
    const value = current.get(key);
    if (value) query.set(key, value);
  }
  return <Link {...props} href={"/trends?" + query} />;
}

function Owner({ agents, agentId, days }: { agents: AgentMetrics[]; agentId: string; days: number }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  return (
    <label className="mt-4 flex items-center gap-3 text-xs font-medium text-fg-muted">
      Agent
      <select className="input min-w-0 max-w-xs cursor-pointer transition-colors hover:border-line-bright"
        disabled={pending} value={agentId}
        onChange={e => {
          const url = compareHref(days, e.target.value);
          start(() => router.push(url, { scroll: false }));
        }}>
        {!agents.some(a => a.agent_id === agentId) && <option value={agentId} disabled>Choose an agent</option>}
        {agents.map(a => <option key={a.agent_id} value={a.agent_id}>{a.slug}</option>)}
      </select>
      {pending && <span role="status">Loading…</span>}
    </label>
  );
}

function Evidence({ version: v }: { version: VersionMetrics }) {
  const trace = (id: string) => "/traces/" + encodeURIComponent(id);
  return (
    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-signal">
      <Link prefetch={false} className="hover:underline" href={trace(v.latest_trace)}>
        {v.latest_trace === v.failing_trace ? "Latest trace · failed" : "Latest trace"} →
      </Link>
      {v.failing_trace && v.failing_trace !== v.latest_trace &&
        <Link prefetch={false} className="hover:underline" href={trace(v.failing_trace)}>Latest failure →</Link>}
      {v.gate ? <Link prefetch={false} className="hover:underline" href={"/gates/" + encodeURIComponent(v.gate.id)}>
        CI gate · {v.gate.status} →
      </Link> : <span className="text-fg-muted">No matched CI gate</span>}
    </div>
  );
}

type Props = {
  agents: AgentMetrics[];
  now: string;
  days: number;
  agentId?: string;
  versions?: VersionMetrics[];
  initialA?: string;
  initialB?: string;
};

function MissingSelection({ agents, agentId, days, versions = [] }: Omit<Props, "now">) {
  if (!agents.length) return <>No registered agents have traces in the last {days} days.</>;
  if ((agentId === undefined ? agents : versions).length >= 2) {
    return <>This selection is unavailable in the last {days} days.{" "}
      <Link className="text-signal hover:underline" href={compareHref(days, agentId)}>Reset selection</Link></>;
  }
  if (agentId === undefined) {
    return <>Only <strong className="break-all text-fg">{agents[0].slug}</strong> has traces in the last {days} days.
      {" "}Comparison needs two agents with traces.</>;
  }
  const owner = agents.find(a => a.agent_id === agentId);
  if (!owner) return <>This agent has no traces in the last {days} days. Choose another agent.</>;
  return <>
    {versions.length ? <>Only <strong className="break-all text-fg">{versions[0].version}</strong> was observed</>
      : "No distinct versions were observed"} for <strong className="break-all text-fg">{owner.slug}</strong> in the last {days} days.
    {" "}Comparison needs traces tagged with two different versions of this agent.
  </>;
}

export function Compare({ agents, now, days, agentId, versions = [], initialA, initialB }: Props) {
  const byVersion = agentId !== undefined;
  const rows: Row[] = byVersion
    ? versions.map(v => ({ ...v, version: v, id: v.version_id, label: v.version }))
    : agents.map(a => ({ ...a, id: a.agent_id, label: a.slug }));
  // Versions are ordered by last observation, newest first. Put the newest on B.
  const [left, setLeft] = useState(initialA || (byVersion ? rows[1] : rows[0])?.id);
  const [right, setRight] = useState(initialB || (byVersion ? rows[0] : rows[1])?.id);
  const a = rows.find(r => r.id === left);
  const b = rows.find(r => r.id === right && r !== a);
  const url = a && b ? compareHref(days, agentId, a.id, b.id) : null;
  useEffect(() => {
    if (url && location.pathname + location.search !== url) window.history.replaceState(null, "", url);
  }, [url]);

  return (
    <section className="card min-w-0 p-4 sm:p-6">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-display text-lg font-semibold">Compare</h2>
        <div className="flex rounded-lg border border-line bg-ink-900 p-1 text-[13px] font-medium">
          {["Agents", "Versions"].map(mode => {
            const active = byVersion === (mode === "Versions");
            const target = mode === "Versions" ? agentId ?? a?.id ?? agents[0]?.agent_id ?? "" : undefined;
            return (
              <Link key={mode} prefetch={false} scroll={false} aria-current={active ? "page" : undefined}
                href={active && url ? url : compareHref(days, target)}
                className={`rounded-md px-3 py-1.5 transition-colors ${active ? "bg-ink-600 text-fg shadow-sm" : "text-fg-muted hover:text-fg"}`}>
                {mode}
              </Link>
            );
          })}
        </div>
        {!byVersion && <DocLink path="/product/trends#compare-agents" />}
        {a && b && <button type="button" className="btn-ghost ml-auto" onClick={() => {
          setLeft(b.id);
          setRight(a.id);
        }}>Swap</button>}
      </div>
      {byVersion && agents.length > 0 && <Owner agents={agents} agentId={agentId} days={days} />}
      {!a || !b ? (
        <p role="status" className="mt-3 text-sm leading-6 text-fg-muted">
          <MissingSelection agents={agents} agentId={agentId} days={days} versions={versions} />
          {days < 90 && <>{" "}<Link className="text-signal hover:underline" href={compareHref(90, agentId, initialA, initialB)}>Try 90 days →</Link></>}
        </p>
      ) : (
        <>
          <div className="mt-5 grid grid-cols-2 gap-3 sm:gap-6">
            {[a, b].map((row, index) => (
              <div key={index} className="min-w-0">
                <label className="block text-xs font-medium text-fg-muted">
                  <span className={index ? "text-t_agent" : "text-signal"}>{index ? "B" : "A"}</span> · {byVersion ? "Version" : "Agent"}
                  <select className="input mt-2 cursor-pointer transition-colors hover:border-line-bright" value={row.id} title={row.label}
                    onChange={e => (index ? setRight : setLeft)(e.target.value)}>
                    {rows.map(option => <option key={option.id} value={option.id}
                      disabled={option === (index ? a : b)}>{option.label}</option>)}
                  </select>
                </label>
                {row.version ? <Evidence version={row.version} /> :
                  <Link prefetch={false} className="mt-2 inline-block text-xs text-signal hover:underline"
                    href={tracesLink(now, days) + "&agent=" + encodeURIComponent(row.id)}>
                    View {count(row.traces)} {row.traces === 1 ? "trace" : "traces"} →
                  </Link>}
              </div>
            ))}
          </div>
          <Results a={a} b={b} days={days} />
        </>
      )}
    </section>
  );
}

function Results({ a, b, days }: { a: Row; b: Row; days: number }) {
  return (
    <>
      <div className="mt-5 overflow-x-auto">
        <table className="w-full text-right text-xs tabular-nums sm:text-[13px]">
          <thead className="text-xs text-fg-muted">
            <tr>
              <th className="py-3 text-left font-medium">Last {days} days</th>
              {[a, b].map((row, i) => <th key={row.id} className="px-2 font-medium sm:px-3">
                <span className="ml-auto block max-w-16 truncate sm:max-w-44" title={row.label}>
                  <b className={i ? "text-t_agent" : "text-signal"}>{i ? "B" : "A"}</b> · {row.label}
                </span>
              </th>)}
              <th className="whitespace-nowrap font-medium">B − A</th>
            </tr>
          </thead>
          <tbody>{measures.map(({ label, value, format }) => {
            const x = value(a), y = value(b);
            if (!a.version && x === null && y === null) return null;
            return (
              <tr key={label} className="border-t border-line">
                <th scope="row" className="py-3 text-left font-medium text-fg-muted">{label}</th>
                <td className="whitespace-nowrap px-2 sm:px-3">{x === null ? "—" : format(x)}</td>
                <td className="whitespace-nowrap px-2 sm:px-3">{y === null ? "—" : format(y)}</td>
                <td className="whitespace-nowrap text-fg-muted">{x === null || y === null ? "—" : difference(y - x, format)}</td>
              </tr>
            );
          })}</tbody>
        </table>
      </div>
      <p className="mt-4 text-xs leading-5 text-fg-muted">
        Rate differences use percentage points (pp). Errors come from spans.{" "}
        {a.version && b.version ? <>
          Failure rate uses only traces with a non-advisory online pass or fail. Cost requires a price on each span with tokens.
          {" "}A dash means no measurement. CI links require a matching trace among the 200 most recent CI candidates.
          {Math.min(a.version.evaluated, b.version.evaluated) < 30 && " Fewer than 30 evaluated traces on at least one side. Rates and percentiles may vary widely."}
        </> : <>Failures come from non-advisory evaluations.
          {Math.min(a.traces, b.traces) < 30 && " At least one agent has fewer than 30 traces. Rates and percentiles may vary widely."}</>}
      </p>
    </>
  );
}
