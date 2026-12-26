"use client";

import Link from "next/link";
import { useState } from "react";
import { DocLink } from "@/app/components/DocLink";
import { dur } from "@/app/components/ops-format";
import type { AgentMetrics } from "@/app/lib/trends";
import { count, percent, tracesLink } from "./series";

type Measure = {
  label: string;
  value: (agent: AgentMetrics) => number;
  format: (n: number) => string;
};

const measures: Measure[] = [
  { label: "Traces", value: a => a.traces, format: count },
  { label: "Failing traces", value: a => a.failures, format: count },
  { label: "Failure rate", value: a => 100 * a.failures / a.traces, format: percent },
  { label: "Error rate", value: a => 100 * a.errors / a.traces, format: percent },
  { label: "p50 latency", value: a => a.p50, format: dur },
  { label: "p95 latency", value: a => a.p95, format: dur },
  { label: "Tokens", value: a => a.tokens, format: count },
  { label: "Tokens / trace", value: a => a.tokens / a.traces, format: count },
];

function difference(delta: number, format: Measure["format"]) {
  if (!delta) return "0";
  const magnitude = Math.abs(delta);
  const amount = format === percent ? percent(magnitude).replace("%", " pp")
    : magnitude < .001 ? "<0.001" : format(magnitude);
  return (delta < 0 ? "−" : "+") + amount;
}

export function Compare({ agents, now, days }: { agents: AgentMetrics[]; now: string; days: number }) {
  const [left, setLeft] = useState(agents[0]?.agent_id);
  const [right, setRight] = useState(agents[1]?.agent_id);
  const a = agents.find(agent => agent.agent_id === left) ?? agents[0];
  const b = agents.find(agent => agent.agent_id === right && agent !== a) ?? agents.find(agent => agent !== a);
  const link = (agent: AgentMetrics) => tracesLink(now, days) + "&agent=" + encodeURIComponent(agent.agent_id);

  return (
    <section className="card min-w-0 p-4 sm:p-6">
      <div className="flex items-center gap-3">
        <h2 className="font-display text-lg font-semibold">Compare agents</h2>
        <DocLink path="/product/trends#compare-agents" />
        {a && b && <button type="button" className="btn-ghost ml-auto" onClick={() => {
          setLeft(b.agent_id);
          setRight(a.agent_id);
        }}>Swap</button>}
      </div>
      {!a || !b ? (
        <p className="mt-3 text-sm text-fg-muted">
          {a ? <>Only <strong className="break-all text-fg">{a.slug}</strong> has</> : "No registered agents have"} traces in the last {days} days.
          {" "}Comparison needs two agents with traces. {days < 90 && <Link className="text-signal hover:underline" href="/trends?view=compare&days=90">Try 90 days →</Link>}
        </p>
      ) : (
        <>
          <div className="mt-5 grid grid-cols-2 gap-3 sm:gap-6">
            {[a, b].map((agent, index) => (
              <div key={index} className="min-w-0">
                <label className="block text-xs font-medium text-fg-muted">
                  <span className={index ? "text-t_agent" : "text-signal"}>{index ? "B" : "A"}</span> · Agent
                  <select className="input mt-2" value={agent.agent_id}
                    onChange={e => (index ? setRight : setLeft)(e.target.value)}>
                    {agents.map(option => <option key={option.agent_id} value={option.agent_id}
                      disabled={option === (index ? a : b)}>{option.slug}</option>)}
                  </select>
                </label>
                <Link prefetch={false} className="mt-2 inline-block text-xs text-signal hover:underline" href={link(agent)}>
                  View {count(agent.traces)} {agent.traces === 1 ? "trace" : "traces"} →
                </Link>
              </div>
            ))}
          </div>
          <div className="mt-5 overflow-x-auto">
            <table className="w-full whitespace-nowrap text-right text-[13px] tabular-nums">
              <thead className="text-xs text-fg-muted">
                <tr>
                  <th className="py-3 text-left font-medium">Last {days} days</th>
                  {[a, b].map((agent, i) => <th key={agent.agent_id} className="px-3 font-medium">
                    <span className="ml-auto block max-w-44 truncate" title={agent.slug}>
                      <b className={i ? "text-t_agent" : "text-signal"}>{i ? "B" : "A"}</b> · {agent.slug}
                    </span>
                  </th>)}
                  <th className="font-medium">B − A</th>
                </tr>
              </thead>
              <tbody>{measures.map(({ label, value, format }) => (
                <tr key={label} className="border-t border-line">
                  <th scope="row" className="py-3 text-left font-medium text-fg-muted">{label}</th>
                  <td className="px-3">{format(value(a))}</td>
                  <td className="px-3">{format(value(b))}</td>
                  <td className="text-fg-muted">{difference(value(b) - value(a), format)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <p className="mt-4 text-xs leading-5 text-fg-muted">
            Rate differences use percentage points (pp). Failures come from non-advisory evaluations. Errors come from spans.
            {Math.min(a.traces, b.traces) < 30 && " At least one agent has fewer than 30 traces. Rates and percentiles may vary widely."}
          </p>
        </>
      )}
    </section>
  );
}
