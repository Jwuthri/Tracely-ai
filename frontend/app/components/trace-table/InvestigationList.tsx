"use client";

import { gradeLabels } from "../../lib/tracesView";
import clsx from "clsx";
import Link from "next/link";
import { useEffect, useState } from "react";
import type { ConvNode, EvalScore, FullTurn } from "../../lib/api";
import { listEvaluators, type EvaluatorDef } from "../../lib/evaluators";
import { fmtUsd } from "../../lib/usage";
import { readSide, toParts } from "../chat-view/bubbles";
import { IconChevron, IconError } from "../icons";
import { convHref } from "./cells";
import { fmtDateTime, fmtMs, fmtTokens } from "./format";
import { ExternalLink } from "./icons";
import { useConversationTree } from "./useConversationTree";

const grid = "grid min-w-0 items-center gap-x-4 sm:grid-cols-[minmax(0,1fr)_7rem_8rem_5rem] xl:grid-cols-[minmax(0,1fr)_8rem_9rem_6rem_5rem]";
const link = "inline-flex min-h-10 items-center gap-1.5 rounded text-[13px] font-medium text-signal hover:underline sm:min-h-7";

function preview(raw: string | null, role: "user" | "assistant") {
  const side = readSide(raw, role);
  if (!side) return "";
  const parts = toParts(side.content);
  const text = parts.find((p) => p.kind === "text");
  if (text) {
    const line = text.text.trim().replace(/\s+/g, " ");
    return line.length > 240 ? line.slice(0, 240) + "…" : line;
  }
  if (side.calls.length) return `Tool call · ${side.calls[0].name}`;
  if (parts.length) return parts[0].kind === "data" ? "Structured data" : "Attachment";
  return "";
}

type Registry = Map<string, EvaluatorDef>;

// Use the server's flags for both levels. A raw FAIL can be advisory, even alongside
// a blocking failure. Only use scores as evidence, never to infer a passing grade.
function failedChecks(scores: EvalScore[], registry: Registry) {
  return scores.filter((score) => {
    const config = registry.get(score.name)?.config;
    return score.verdict === "FAIL" && !(config && "advisory" in config && config.advisory === true);
  });
}

function Checks({ scores, registry }: { scores: EvalScore[]; registry: Registry }) {
  return scores.map((score, i) => (
    <div key={i} className="border-l-2 border-fail/50 pl-3 text-[13px] leading-5">
      <span className="font-medium text-fail">{registry.get(score.name)?.name || score.name}</span>
      {score.comment && <p className="whitespace-pre-wrap text-fg">{score.comment}</p>}
    </div>
  ));
}

function Details({ conv, checks, registry, turns }: {
  conv: ConvNode;
  checks: EvalScore[];
  registry: Registry;
  turns: FullTurn[] | "loading" | undefined;
}) {
  const href = convHref(conv);
  const answer = preview(conv.last_output, "assistant");
  const failed = Array.isArray(turns) && turns.some((t) => t.failing || t.verdict === "FAIL");
  return (
    <div className="space-y-3 bg-ink-900/60 px-4 pb-4 pt-3 [overflow-wrap:anywhere] sm:pl-12 sm:pr-6">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
        <Link prefetch={false} href={href} className={link}>Open conversation <ExternalLink className="h-3.5 w-3.5" /></Link>
        <Link prefetch={false} href={href + "?view=timeline"} className={link}>Timeline</Link>
        <Link prefetch={false} href={href + "/evals"} className={link}>Evaluations</Link>
        <span className="text-xs tabular-nums text-fg-muted sm:ml-auto">
          {conv.tokens.toLocaleString("en-US")} tokens · {fmtUsd(conv.cost)}
          {conv.max_latency != null && <> · Slowest turn {fmtMs(conv.max_latency)}</>}
        </span>
      </div>
      <Checks scores={checks} registry={registry} />
      {answer && <p className="text-[13px] leading-5 text-fg"><span className="mr-2 text-fg-muted">Last response</span>{answer}</p>}
      {!Array.isArray(turns) ? (
        <p role="status" className="text-xs text-fg-muted">Loading turns…</p>
      ) : turns.length === 0 ? (
        <p role="status" className="text-xs text-fg-muted">Turn details unavailable. Open the conversation to inspect it.</p>
      ) : (
        <div className="space-y-2">
          <h3 className="text-xs font-medium text-fg-muted">{failed ? "Failing turns" : "Turns"}</h3>
          <ol className="max-h-80 divide-y divide-line overflow-y-auto rounded-lg border border-line bg-ink-800">
            {turns.map((turn, i) => {
              const failing = turn.failing || turn.verdict === "FAIL";
              if (failed && !failing) return null;
              const trace = "/traces/" + encodeURIComponent(turn.trace_id);
              const reasons = failing ? failedChecks(turn.scores, registry).filter((s) => s.evaluation_level !== "CONVERSATION") : [];
              return (
                <li key={turn.trace_id} className="space-y-2 px-3 py-2">
                  <div className="flex flex-wrap items-center gap-x-3 text-xs">
                    <Link prefetch={false} href={trace + "?view=conversation"} className={link}>
                      Turn {i + 1} <ExternalLink className="h-3 w-3" />
                    </Link>
                    <span className="order-last w-full min-w-0 break-words pb-1 text-fg sm:order-none sm:w-auto sm:flex-1 sm:pb-0">
                      {preview(turn.input, "user") || preview(turn.output, "assistant") || turn.trace_id}
                    </span>
                    <span className="ml-auto tabular-nums text-fg-muted">{fmtMs(turn.latency_ms)}</span>
                    <Link prefetch={false} href={trace + "?view=timeline"} className={link}>Inspect steps</Link>
                  </div>
                  <Checks scores={reasons} registry={registry} />
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </div>
  );
}

export function InvestigationList({ conversations }: { conversations: ConvNode[] }) {
  const { turns, openConv, toggleConv } = useConversationTree(conversations);
  const [registry, setRegistry] = useState<Registry>(new Map());
  const hasFailures = conversations.some((c) => c.failing);
  useEffect(() => {
    if (!hasFailures) return;
    let active = true;
    void listEvaluators().then((defs) => {
      if (active) setRegistry(new Map(defs.map((ev) => [ev.score_name, ev])));
    }).catch(() => {});
    return () => { active = false; };
  }, [hasFailures]);

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-ink-800">
      <div aria-hidden className={clsx(grid, "max-sm:hidden border-b border-line bg-ink-700/50 py-2.5 pl-12 pr-12 text-xs font-medium text-fg-muted sm:grid")}>
        <span>Conversation</span><span>Outcome</span><span>Last activity</span>
        <span className="text-right">Duration</span><span className="hidden text-right xl:block">Tokens</span>
      </div>
      <ul className="divide-y divide-line-soft" aria-label="Conversations">
        {conversations.map((conv) => {
          const open = openConv.has(conv.thread);
          const title = preview(conv.first_input, "user") || conv.thread;
          const updated = fmtDateTime(conv.last_ts);
          const elapsed = Date.parse(conv.last_ts) - Date.parse(conv.first_ts);
          const duration = fmtMs(Number.isFinite(elapsed) ? elapsed : null);
          const checks = conv.failing ? failedChecks(conv.scores ?? [], registry) : [];
          const first = checks[0];
          return (
            <li key={conv.thread}>
              <div className={clsx("flex items-center transition-colors hover:bg-ink-700/60 focus-within:bg-ink-700/60", open && "bg-ink-700/50")}>
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => toggleConv(conv.thread)}
                  className="flex min-w-0 flex-1 items-center gap-2 py-3 pl-2 text-left focus-visible:outline-offset-[-2px] sm:gap-4 sm:pl-4"
                >
                  <IconChevron aria-hidden className={clsx("h-4 w-4 shrink-0 text-fg-muted", open && "rotate-90 text-signal")} />
                  <span className={clsx(grid, "flex-1 gap-y-1 text-xs tabular-nums text-fg-muted")}>
                    <span className="min-w-0 space-y-1">
                      <span className="line-clamp-2 text-sm font-medium text-fg [overflow-wrap:anywhere] sm:line-clamp-1">{title}</span>
                      <span className="block truncate">
                        {conv.agent && <>{conv.agent} · </>}{conv.turns} {conv.turns === 1 ? "turn" : "turns"}
                        {conv.model && <> · {conv.model}</>}
                      </span>
                      {first && <span className="block truncate text-fail">{registry.get(first.name)?.name || first.name}{first.comment && " · " + first.comment}</span>}
                    </span>
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      {conv.failing ? (
                        <span className="inline-flex items-center gap-1 rounded-md bg-fail/10 px-2 py-1 font-medium text-fail">
                          <IconError aria-hidden className="h-3.5 w-3.5" /> {gradeLabels.FAIL}
                        </span>
                      ) : (
                        <span className={clsx(conv.grade === "PASS" && "text-ok", conv.grade === "ERROR" && "text-warn")}>
                          {gradeLabels[conv.grade ?? "UNGRADED"]}
                        </span>
                      )}
                      <span className="sm:hidden" suppressHydrationWarning>{updated.slice(5, 16)} · {duration}</span>
                    </span>
                    <time className="hidden sm:block" dateTime={conv.last_ts} suppressHydrationWarning>{updated.slice(0, 16)}</time>
                    <span className="hidden text-right sm:block">{duration}</span>
                    <span className="hidden text-right xl:block">{fmtTokens(conv.tokens)}</span>
                  </span>
                </button>
                <Link prefetch={false} href={convHref(conv)} aria-label={`Open conversation: ${title}`} title="Open conversation"
                  className="mx-0.5 grid h-11 w-11 shrink-0 place-items-center rounded-lg text-fg-muted hover:bg-ink-600 hover:text-signal">
                  <ExternalLink aria-hidden className="h-4 w-4" />
                </Link>
              </div>
              {open && <Details conv={conv} checks={checks} registry={registry} turns={turns[conv.thread]} />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
