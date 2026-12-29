"use client";

import Link from "next/link";
import { useState } from "react";
import { WorkflowPanel } from "@/app/components/WorkflowPanel";
import { useGuide, guideKey } from "@/app/components/GuideSession";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { workflows } from "@/app/lib/workflows";

const terms = [
  ["Agent", "The application or assistant you monitor. Select one to see its performance."],
  ["Trace", "A record of one run, including messages, model decisions and tool calls."],
  ["Issue", "A group of similar failures that may have the same cause."],
  ["Incident", "An event that crossed an alert threshold and needs attention."],
  ["Petri", "Tracely’s safety testing tools. An audit checks how an agent responds to challenging scenarios."],
  ["Evaluator", "A check that grades a conversation, turn or step. Each evaluator adds a score column in Traces."],
  ["Judge", "A model that grades what happened. Compare its decisions with human reviews in the benchmark."],
  ["Regression case", "A repeatable test that checks whether a previous failure has returned."],
  ["CI gate", "A release check that can block a code change when required tests fail or cannot run."],
  ["Payment key", "An identifier reused on retries so a provider can process a payment only once. Also called an idempotency key."],
  ["Preflight", "A comparison of original and proposed decisions against the same simulated scenarios."],
  ["Span", "A timed step within a trace, such as a tool call or model generation."],
  ["Holdout", "A set of examples reserved for evaluating a fix after development."],
];

export function GuidePicker({demo}:{demo:boolean}) {
  const start = useGuide();
  const [advanced, setAdvanced] = useAdvancedMode();
  const [search, setSearch] = useState("");
  const query = search.trim().toLowerCase();
  const results = terms.filter(pair=>pair.join(" ").toLowerCase().includes(query));
  return <>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-display text-lg font-semibold">What do you want to do?</h2>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={advanced} onChange={e=>setAdvanced(e.currentTarget.checked)}/>
        Advanced mode
      </label>
    </div>
    <div className="grid gap-4 md:grid-cols-2">
      {workflows(demo).map(g=><WorkflowPanel key={g.id} title={g.title} description={g.description}>
        {advanced && <ol className="mb-4 list-inside list-decimal space-y-1 text-sm text-fg-muted">
          {g.steps.map(s=><li key={s.href}><Link className="hover:text-signal hover:underline" prefetch={false}
            onClick={()=>start(guideKey(demo,g.id))} href={s.href}>{s.title}</Link></li>)}
        </ol>}
        <Link prefetch={false} className="inline-flex min-h-9 items-center gap-2 font-medium text-sm text-signal hover:underline"
          href={g.steps[0].href} onClick={()=>start(guideKey(demo,g.id))} aria-label={"Start guide · "+g.title}>
          Start guide <span className="font-normal text-fg-muted">· {g.steps.length} steps</span> →
        </Link>
      </WorkflowPanel>)}
    </div>
    <WorkflowPanel title="Glossary" description="Search by term or description."
      action={<input aria-label="Search glossary" type="search" className="input w-full min-w-0 sm:w-64" placeholder="Try judge or payment key" value={search} onChange={e=>setSearch(e.target.value)}/>}>
      {!results.length && <p role="status" className="text-sm text-fg-muted">No matches. Try another term.</p>}
      <dl className="grid gap-4 text-sm sm:grid-cols-2">
        {(advanced || query ? results : results.slice(0,4)).map(([word,meaning])=><div key={word}>
          <dt className="font-medium">{word}</dt><dd className="mt-1 leading-relaxed text-fg-muted">{meaning}</dd>
        </div>)}
      </dl>
      {!query && !advanced && <p className="mt-4 text-xs text-fg-muted">Search all {terms.length} terms, or use Advanced mode to show every term and jump directly to any step.</p>}
    </WorkflowPanel>
    <Link href="/tour" className="inline-block text-sm text-signal hover:underline" onClick={()=>start(null)}>Browse the full product tour →</Link>
  </>;
}
