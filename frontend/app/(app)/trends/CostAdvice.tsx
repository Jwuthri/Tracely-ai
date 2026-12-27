"use client";

import { useState } from "react";
import type { ComparableSpend, CostReport } from "@/app/lib/costs";
import { tokens, usd } from "@/app/components/ops-format";
import { count } from "./series";

type Option = {
  title: string;
  detail: string;
  delta: number;
  trace?: string | null;
};

function price(text: string) {
  if (!/^(?:\d+\.?\d*|\.\d+)$/.test(text.trim())) return null;
  const n = Number(text);
  return n <= 100_000 ? n : null;
}

function change(amount: number) {
  const value = Number(amount.toFixed(9));
  return value === 0 ? "No change" : usd(Math.abs(value)) + (value > 0 ? " less" : " more");
}

function estimates(report: CostReport, replace?: Option) {
  const options: Option[] = [];
  for (const agent of report.agents) {
    const spend = agent.comparable;
    if (!spend?.usd) continue;
    const total = spend.input + spend.output;
    const target = spend.input >= spend.output ? "Review prompt context" : "Review answer length";
    options.push({
      title: agent.slug + " · Trim tokens by 20%",
      detail: `${target}. ${tokens(total)} tokens · ${count(Math.round(total / spend.calls))} per call · ${usd(spend.usd)} priced`,
      delta: spend.usd * .2,
    });
  }
  for (const agent of report.efficiency?.retries ?? []) {
    if (!agent.retry_usd) continue;
    const n = agent.retry_calls - agent.retry_unpriced;
    options.push({
      title: agent.slug + " · Halve retry spend",
      detail: `${count(n)} priced repeat${n === 1 ? "" : "s"} after errors · ${usd(agent.retry_usd)}. Verify which were needed.`,
      delta: agent.retry_usd * .5,
      trace: agent.retry_trace,
    });
  }
  if (replace && replace.delta > 0) options.push(replace);
  return options.sort((a, b) => b.delta - a.delta).slice(0, 5);
}

function reprice(model: string, spend: ComparableSpend, input: number, output: number): Option {
  const proposed = (spend.input * input + spend.output * output) / 1_000_000;
  return {
    title: model + " · Alternative rates",
    detail: `${usd(spend.usd)} → ${usd(proposed)} across ${count(spend.calls)} priced calls`,
    delta: Number((spend.usd - proposed).toFixed(9)),
  };
}

function Gaps({ costs }: { costs: CostReport }) {
  const gaps = costs.gaps;
  if (!gaps || !costs.application.unpriced_calls) return null;
  return (
    <div className="space-y-1.5 border-b border-line pb-3">
      <h3 className="font-semibold">Why calls were excluded</h3>
      {gaps.missing_model > 0 && <p><b>{count(gaps.missing_model)} missing model ID.</b> Send the request or response model on each generation.</p>}
      {gaps.missing_tokens > 0 && <p><b>{count(gaps.missing_tokens)} missing token usage.</b> Include input and output counts, even when streaming.</p>}
      {gaps.missing_price > 0 && <p><b>{count(gaps.missing_price)} with a model and usage but no stored price.</b> Group by Model to check IDs.{" "}
        {costs.can_edit ? "Set custom prices below for uncatalogued models." : "Ask an admin to price uncatalogued models."} Changes apply to future calls.</p>}
    </div>
  );
}

export function CostAdvice({ costs }: { costs: CostReport }) {
  const [index, setIndex] = useState(0);
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const models = costs.models.filter(m => m.comparable);
  const model = models[index] ?? models[0];
  const sample = model?.comparable;
  const i = price(input), o = price(output);
  const invalid = (input !== "" && i === null) || (output !== "" && o === null);
  const alternative = sample && i !== null && o !== null ? reprice(model.model, sample, i, o) : undefined;
  const options = estimates(costs, alternative);
  const days = costs.elapsed_days ?? costs.days;
  const scale = days >= 1 ? 30 / days : 1;
  const mostTokens = costs.agents.reduce<CostReport["agents"][number] | undefined>(
    (best, agent) => !best || agent.tokens > best.tokens ? agent : best, undefined);
  const largest = costs.agents[0];

  return (
    <details className="mx-5 mb-3 rounded-lg border border-line px-3 py-2.5 text-xs tabular-nums">
      <summary className="cursor-pointer font-medium">
        Cost opportunities
        <span className="ml-2 font-normal text-fg-muted">
          {costs.application.unpriced_calls > 0 ? "Review pricing gaps" : "Explore potential savings"}
          {sample && " · Simulate rates"}
        </span>
      </summary>
      <div className="mt-3 space-y-4 leading-relaxed">
        <Gaps costs={costs} />
        <div className="grid gap-x-6 gap-y-4 lg:grid-cols-[1.4fr_1fr]">
          <div className="min-w-0">
            <h3 className="font-semibold">Potential savings · {days >= 1 ? "30-day estimate" : "selected period"}</h3>
            <p className="mt-1 break-words text-fg-muted">
              {largest && largest.reported_usd + largest.estimated_usd > 0 &&
                <>Highest priced spend · {largest.slug} ({usd(largest.reported_usd + largest.estimated_usd)}). </>}
              {mostTokens && mostTokens.tokens > 0 &&
                <>Most tokens · {mostTokens.slug} ({tokens(mostTokens.tokens)}).</>}
            </p>
            <ol className="mt-2">
              {options.map(item => (
                <li key={item.title} className="flex items-baseline gap-3 border-t border-line py-2">
                  <div className="min-w-0 flex-1 break-words">
                    <p className="font-medium">{item.title}</p>
                    <span className="text-fg-muted">{item.detail}</span>
                    {item.trace && <a href={`/traces/${encodeURIComponent(item.trace)}`}
                      className="ml-1 text-signal hover:underline">Inspect trace ↗</a>}
                  </div>
                  <b className="text-signal">{usd(item.delta * scale)}</b>
                </li>
              ))}
            </ol>
            {!options.length && <p>No positive savings estimate with the available call data.</p>}
            <p className="mt-1 text-fg-muted">
              {days >= 1 ? "Assumes the same daily traffic for 30 days." : "Select at least 24 hours for a 30-day projection."}
              {" "}Token cuts assume proportional costs. Scenarios can overlap. Compare them individually and verify quality before switching.
            </p>
          </div>
          {sample && <fieldset className="min-w-0 space-y-3">
            <legend className="font-semibold">Simulate alternative rates</legend>
            <label className="block">Current model
              <select className="input mt-1 block w-full" value={index} onChange={e => setIndex(Number(e.target.value))}>
                {models.map((m, n) => <option key={n} value={n}>{m.model}</option>)}
              </select>
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label>Input USD / 1M
                <input className="input mt-1 w-full" inputMode="decimal" placeholder="e.g. 0.50" value={input}
                  aria-invalid={!!input && i === null} onChange={e => setInput(e.target.value)} />
              </label>
              <label>Output USD / 1M
                <input className="input mt-1 w-full" inputMode="decimal" placeholder="e.g. 2.00" value={output}
                  aria-invalid={!!output && o === null} onChange={e => setOutput(e.target.value)} />
              </label>
            </div>
            <p className="text-fg-muted">{count(sample.calls)} of {count(model.calls)} calls had a price and token breakdown.
              {" "}{tokens(sample.input)} in · {tokens(sample.output)} out. Flat rates ignore cache discounts. Simulation only.</p>
            <p role="status" className="rounded-md bg-ink-900 px-3 py-2">
              {invalid ? "Use rates between $0 and $100,000." : alternative ?
                <>{alternative.detail}. <b className={alternative.delta < 0 ? "text-warn" : "text-signal"}>
                  {change(alternative.delta * scale)} {days >= 1 ? "over 30 days" : "in this period"}</b></>
                : "Enter both rates to compare costs at the same token volume."}
            </p>
          </fieldset>}
        </div>
      </div>
    </details>
  );
}
