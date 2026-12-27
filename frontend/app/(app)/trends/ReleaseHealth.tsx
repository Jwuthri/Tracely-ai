"use client";

import Link from "next/link";
import { useState } from "react";
import { DocLink } from "@/app/components/DocLink";
import { IconChevron } from "@/app/components/icons";
import { dur } from "@/app/components/ops-format";
import type { ReleaseReport, ReleaseSample } from "@/app/lib/releases";
import { count, dateLabel, percent } from "./series";

type Release = ReleaseReport["items"][number];

const usd = (value: number) => value > 0 && value < .000001 ? "<$0.000001"
  : "$" + value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 6 });
const stamp = (iso: string) => dateLabel(iso) + " " + iso.slice(11, 16);
const trace = (sample: ReleaseSample) => "/traces/" + encodeURIComponent(sample.example);

type Measure = {
  name: string;
  value: (sample: ReleaseSample) => number | null;
  size: (sample: ReleaseSample) => number;
  format: (n: number) => string;
  floor: number;
};

const measures: Measure[] = [
  { name: "Failure rate", value: s => s.evaluated ? 100 * s.failures / s.evaluated : null,
    size: s => s.evaluated, format: percent, floor: 5 },
  { name: "Runtime errors", value: s => 100 * s.errors / s.traces,
    size: s => s.traces, format: percent, floor: 5 },
  { name: "p95 latency", value: s => s.p95, size: s => s.traces, format: dur, floor: 100 },
  { name: "Cost / priced trace", value: s => s.priced_count ? s.mean_cost : null,
    size: s => s.priced_count, format: usd, floor: .0001 },
];

// Rates change in percentage points. Latency and spend must clear both
// a relative threshold and a floor to avoid flagging noise near zero.
function compare({ before, after }: Release, { name, value, size, format, floor }: Measure) {
  const a = before && value(before), b = value(after);
  const row = { name, prior: a === null ? "—" : format(a), current: b === null ? "—" : format(b) };
  if (!before || a === null || b === null || [before, after].some(s => size(s) < 20 || size(s) < .6 * s.traces)) {
    return { ...row, delta: before ? "Limited data" : "—", direction: null };
  }
  const rate = format === percent;
  const threshold = rate ? floor : Math.max(floor, .2 * a);
  const diff = Math.abs(b - a);
  const direction = diff + 1e-12 < threshold ? 0 : Math.sign(b - a);
  const magnitude = rate ? percent(diff).replace("%", " pp") : a ? percent(100 * diff / a) : format(diff);
  const delta = diff < 1e-12 ? "No change" : (b > a ? "+" : "−") + magnitude;
  return { ...row, delta, direction };
}

function assess(item: Release) {
  const rows = measures.map(metric => compare(item, metric));
  const worse = rows.filter(r => r.direction === 1);
  const better = rows.filter(r => r.direction === -1);
  const flags = worse.length ? worse : better;
  const limited = rows.some(r => r.direction === null);
  const strong = [item.before, item.after].every(s =>
    s && s.traces >= 50 && s.evaluated >= .8 * s.traces && s.priced_count >= .8 * s.traces);
  const confidence = limited ? "Limited" : strong ? "High" : "Moderate";
  const status = !item.before ? "No baseline" : worse.length ? "Review" : limited ? "Partial data"
    : better.length ? "Improved" : "No major change";
  return { item, rows, worse, flags, confidence, status };
}

function Coverage({ sample, label }: { sample: ReleaseSample; label: string }) {
  return (
    <div className="min-w-0">
      <Link prefetch={false} className="text-signal hover:underline" href={trace(sample)}>{label} trace ↗</Link>
      <p className="mt-1 break-all font-medium text-fg" title={sample.version}>{sample.label}</p>
      <p>{count(sample.traces)} traces · {percent(100 * sample.evaluated / sample.traces)} graded · {percent(100 * sample.priced_count / sample.traces)} priced</p>
    </div>
  );
}

function ReleaseRow({ result }: { result: ReturnType<typeof assess> }) {
  const { item, rows, worse, flags, confidence, status } = result;
  const { agent, before, after, start, cut, end } = item;
  const tone = worse.length ? "text-fail" : status === "Improved" ? "text-ok" : "text-fg-muted";
  return (
    <details className="group border-t border-line">
      <summary className="flex cursor-pointer list-none items-center gap-3 py-4 text-[13px] [&::-webkit-details-marker]:hidden">
        <IconChevron aria-hidden className="h-4 w-4 shrink-0 text-fg-muted transition-transform group-open:rotate-90" />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline justify-between gap-3">
            <strong className="truncate font-semibold">{agent}</strong>
            <span className={`shrink-0 font-medium ${tone}`}>{status}</span>
          </span>
          <span className="mt-1 flex flex-wrap justify-between gap-x-4 gap-y-1 text-xs text-fg-muted">
            <span className="truncate">{dateLabel(cut)} · {before && before.label + " → "}{after.label}</span>
            {flags.length > 0 && <span>{flags[0].name} {flags[0].delta}{flags.length > 1 && ` · ${flags.length - 1} more`}</span>}
          </span>
        </span>
      </summary>
      <div className="pb-5 text-xs leading-5 text-fg-muted">
        <div className="mb-3 flex flex-wrap justify-between gap-x-4">
          <span>{stamp(start)} → <strong className="font-medium text-fg">{stamp(cut)}</strong> → {stamp(end)} UTC</span>
          {before && <span>{confidence} confidence</span>}
        </div>
        <div className="grid gap-3 rounded-lg bg-ink-900 p-3 sm:grid-cols-2">
          {before ? <Coverage sample={before} label="Before" /> :
            <p>No other version ran in the matching period before this release.</p>}
          <Coverage sample={after} label="After" />
        </div>
        <div className="my-3 overflow-x-auto">
          <table aria-label={agent + " release metrics"} className="w-full text-right tabular-nums">
            <thead><tr>
              <th className="text-left font-medium">Metric</th>
              <th className="font-medium">Before</th><th className="font-medium">After</th><th className="font-medium">Change</th>
            </tr></thead>
            <tbody>{rows.map(r => (
              <tr key={r.name} className="border-t border-line">
                <th scope="row" className="py-1.5 pr-2 text-left font-normal">{r.name}</th>
                <td className="pl-1">{r.prior}</td><td className="pl-1 font-medium text-fg">{r.current}</td>
                <td className={`pl-1 ${r.direction === 1 ? "text-fail" : r.direction === -1 ? "text-ok" : ""}`}>
                  {!!r.direction && <span className="sr-only">{r.direction === 1 ? "Regression " : "Improvement "}</span>}{r.delta}
                </td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        {before && <div className="flex flex-wrap items-baseline justify-between gap-2">
          <p>Each metric needs 20 samples and 60% coverage on both sides.</p>
          <Link prefetch={false} className="font-medium text-signal hover:underline"
            href={trace(before) + "?" + new URLSearchParams({ compare: after.example })}>Compare example traces →</Link>
        </div>}
      </div>
    </details>
  );
}

export function ReleaseHealth({ report }: { report: ReleaseReport | null }) {
  const [limit, setLimit] = useState(3);
  const results = (report?.items ?? []).map(assess).sort((a, b) => b.worse.length - a.worse.length);
  const review = results.filter(r => r.worse.length).length;
  return (
    <section className="card min-w-0 px-5 pt-4" aria-labelledby="release-health">
      <div className="flex items-center gap-3">
        <h2 id="release-health" className="mr-auto text-[15px] font-semibold">Release health</h2>
        {review > 0 && <span className="text-xs font-medium text-fail">{review} to review</span>}
        <DocLink path="/product/trends#release-health" />
      </div>
      <p className="mb-4 mt-1 text-[13px] text-fg-muted">
        {!report ? "Release data couldn’t load. Refresh or try a shorter range." : !results.length
          ? "No new versions detected. Send production traces with agent versions to compare releases."
          : "Each agent’s newest version by first observed production traffic. Expand to compare equal periods."}
      </p>
      {results.slice(0, limit).map(result => <ReleaseRow key={result.item.agent_id + ":" + result.item.after.version} result={result} />)}
      {results.length > limit && <button type="button" className="mb-4 text-xs font-medium text-signal hover:underline"
        onClick={() => setLimit(limit + 10)}>Show more agents ({results.length - limit})</button>}
    </section>
  );
}
