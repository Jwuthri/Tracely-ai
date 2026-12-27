"use client";

import clsx from "clsx";
import { useState } from "react";
import { IconCheck, IconChevron, IconError } from "@/app/components/icons";
import { Badge, TypeChip } from "@/app/components/ui";
import { conversations, type Call, type Conversation } from "./conversations";

function Evidence({ call }: { call: Call }) {
  return (
    <section aria-label="Tool details" aria-live="polite" className="min-w-0 space-y-4 p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <TypeChip type="tool" />
        <Badge variant={call.error ? "fail" : "ok"}>{call.error ? "Error" : "Success"}</Badge>
      </div>
      <div>
        <h3 className="break-all font-mono text-sm font-semibold">{call.name}</h3>
        <p className="mt-1 font-mono text-xs text-fg-muted">{call.ms} ms</p>
      </div>
      {(["input", "output"] as const).map((key) => (
        <div key={key}>
          <h4 className="mb-2 text-xs font-medium capitalize text-fg-muted">{key}</h4>
          <pre className={clsx("whitespace-pre-wrap rounded-lg border bg-ink-900 p-3 font-mono text-xs leading-relaxed [overflow-wrap:anywhere]",
            call.error && key === "output" ? "border-fail/30 text-fail" : "border-line text-fg")}>
            {JSON.stringify(call[key], null, 2)}
          </pre>
        </div>
      ))}
    </section>
  );
}

function Trace({ conversation }: { conversation: Conversation }) {
  const calls = conversation.turns.flatMap((turn) => turn.calls);
  const failed = calls.find((call) => call.error);
  const [selected, setSelected] = useState(failed ?? calls[calls.length - 1]);

  return (
    <article className="min-w-0">
      <header className="hairline flex flex-wrap items-center justify-between gap-2 px-4 py-4 sm:px-5">
        <div>
          <h2 className="font-display text-xl font-bold">{conversation.title}</h2>
          <p className="mt-1 font-mono text-xs text-fg-muted">
            {conversation.agent} · {conversation.turns.length} turns · {calls.length} tool calls
          </p>
        </div>
        <Badge variant={failed ? "fail" : "ok"} dot>{failed ? "Failed" : "Passed"}</Badge>
      </header>
      <div className={clsx("hairline px-4 py-4 text-sm sm:px-5", failed ? "bg-fail/5" : "bg-ok/5")}>
        <h3 className={clsx("flex items-center gap-2 font-semibold", failed ? "text-fail" : "text-ok")}>
          {failed ? <IconError aria-hidden className="h-4 w-4" /> : <IconCheck aria-hidden className="h-4 w-4" />}
          {conversation.check}
        </h3>
        <p className="mt-1 leading-relaxed">{conversation.finding}</p>
        {conversation.fix && (
          <details className="mt-2">
            <summary className="w-fit cursor-pointer font-medium text-signal hover:underline">How to fix it</summary>
            <p className="mt-1 max-w-2xl leading-relaxed text-fg-muted">{conversation.fix}</p>
          </details>
        )}
      </div>
      <div className="grid xl:grid-cols-[minmax(0,1fr)_minmax(320px,40%)]">
        <section aria-label="Conversation" className="min-w-0 divide-y divide-line px-4 sm:px-5">
          <p className="py-3 text-xs text-fg-muted">Select a tool call to inspect its input and output.</p>
          {conversation.turns.map((turn) => (
            <div key={turn.question} className="space-y-3 py-4 text-sm leading-relaxed">
              <p><span className="mb-1 block text-xs font-semibold text-fg-muted">Customer</span>{turn.question}</p>
              {turn.calls.map((call) => (
                <div key={call.name}>
                  <button type="button" aria-pressed={selected === call} onClick={() => setSelected(call)}
                    className={clsx("flex min-h-11 w-full flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-left font-mono text-xs transition-colors",
                      selected === call ? "border-signal/50 bg-signal/10" : "border-line bg-ink-900 hover:border-signal/40",
                      call.error && "text-fail")}>
                    {call.error ? <IconError aria-label="Error" className="h-4 w-4" /> : <IconCheck aria-label="Success" className="h-4 w-4 text-ok" />}
                    {call.name}
                    <span className="ml-auto text-fg-muted">{call.ms} ms</span>
                    <IconChevron aria-hidden className={clsx("h-3.5 w-3.5", selected === call && "max-xl:rotate-90")} />
                  </button>
                  {selected === call && <div className="rounded-lg bg-ink/50 xl:hidden"><Evidence call={selected} /></div>}
                </div>
              ))}
              <p><span className="mb-1 block text-xs font-semibold text-signal">Agent</span>{turn.answer}</p>
            </div>
          ))}
        </section>
        <div className="hidden border-l border-line bg-ink/40 xl:block">
          <Evidence call={selected} />
        </div>
      </div>
    </article>
  );
}

export function SampleWorkspace() {
  const [current, setCurrent] = useState(conversations[0]);

  return (
    <div className="card grid md:grid-cols-[240px_minmax(0,1fr)] lg:grid-cols-[270px_minmax(0,1fr)]">
      <section aria-label="Conversations" className="border-b border-line p-3 md:border-b-0 md:border-r">
        <h2 className="px-2 py-2 text-sm font-semibold">Conversations</h2>
        <div className="space-y-1">
          {conversations.map((conversation) => (
            <button key={conversation.title} type="button" aria-pressed={conversation === current}
              onClick={() => setCurrent(conversation)}
              className={clsx("flex min-h-11 w-full items-start gap-2 rounded-lg border p-2.5 text-left text-sm transition-colors",
                conversation === current ? "border-signal/30 bg-signal/10" : "border-transparent hover:bg-ink-700")}>
              {conversation.turns.some((turn) => turn.calls.some((call) => call.error)) ? <IconError aria-label="Failed" className="mt-0.5 h-4 w-4 shrink-0 text-fail" />
                : <IconCheck aria-label="Passed" className="mt-0.5 h-4 w-4 shrink-0 text-ok" />}
              <span className="min-w-0 font-medium">
                {conversation.title}
                <span className="mt-1 hidden truncate text-xs font-normal text-fg-muted md:block">{conversation.turns[0].question}</span>
              </span>
            </button>
          ))}
        </div>
      </section>
      <Trace key={current.title} conversation={current} />
    </div>
  );
}
