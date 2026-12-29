"use client";

import { WatchLink } from "./WatchLink";
import clsx from "clsx";
import Link from "next/link";
import type { ReactNode } from "react";
import type { Regression } from "../lib/conversation";
import type { ViewMode } from "../lib/traceViewMode";
import { fmtUsd } from "../lib/usage";
import { ViewSwitch } from "./chat-view/ViewSwitch";
import { CopyId } from "./CopyId";
import { PromoteButton } from "./PromoteButton";
import { SaveAsScenarioButton } from "./SaveAsScenarioButton";
import { ShareButton } from "./ShareButton";
import { IconArrowLeft } from "./icons";
import { Badge, verdictVariant } from "./ui";

/* The chrome every lens of a conversation wears. Conversation, Detailed and Timeline are client
   state on the conversation page; Replay and Fleet are their own routes — but all of them keep the same header
   and the same strip, so switching lens never looks like landing in a different app. */

export type ConvView = "table" | "timeline" | "replay" | "fleet";

export function ConversationHeader({
  threadId, turns, usage, agentRef, firstInput, regression,
}: {
  threadId: string; turns: number; usage: Record<string, number>;
  agentRef: string; firstInput: string; regression: Regression;
}) {
  return (
    <header className="reveal">
      <Link href="/traces" className="inline-flex items-center gap-1.5 text-[13px] text-fg-muted transition-colors hover:text-signal">
        <IconArrowLeft className="h-4 w-4" /> Traces
      </Link>
      <div className="mt-4 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-x-3"><h1 className="font-display text-[22px] font-extrabold tracking-tight">Conversation</h1><WatchLink /></div>
          <div className="mt-2 flex flex-wrap items-center gap-3 font-mono text-[11.5px] text-fg-faint">
            <CopyId value={threadId} label="thread id" />
            <span>{turns} turns</span>
            {usage.input_tokens ? <span>{usage.input_tokens.toLocaleString("en-US")} in</span> : null}
            {usage.cached_tokens ? <span>{usage.cached_tokens.toLocaleString("en-US")} cached</span> : null}
            {usage.output_tokens ? <span>{usage.output_tokens.toLocaleString("en-US")} out</span> : null}
            {usage.total_tokens ? <span>{usage.total_tokens.toLocaleString("en-US")} tokens</span> : null}
            {usage.cost ? <span className="text-syn-bool/90">{fmtUsd(usage.cost)}</span> : null}
          </div>
        </div>
        {/* Only ACTIONS live up here — the lenses are tabs, and the grading hangs off the
            verdict pill. A header of eight equal ghost buttons said nothing was important. */}
        <div className="flex flex-wrap items-center gap-3">
          {regression.traceId && <PromoteButton traceId={regression.traceId} />}
          {regression.caseId && <Link href={`/cases/${regression.caseId}`} className="btn-ghost">⚑ Case</Link>}
          {turns > 0 && agentRef && (
            <SaveAsScenarioButton
              threadId={threadId}
              agent={agentRef}
              defaultTitle={firstInput ? `Prod · ${firstInput.slice(0, 70)}` : undefined}
            />
          )}
          {turns > 0 && <ShareButton threadId={threadId} />}
        </div>
      </div>
    </header>
  );
}

export const TAB = "relative flex items-center gap-2 px-4 py-2.5 text-[13px] font-medium transition-colors";
const underline = <span className="absolute inset-x-3 -bottom-px h-0.5 rounded bg-signal" />;

/**
 * The strip, on three kinds of page:
 *   - the conversation page (`onMode`): the Conversation | Detailed switch, then Timeline as a
 *     client tab beside it, whichever of the two was showing;
 *   - Replay / Fleet (no callbacks): the same strip, but every way back is a link;
 *   - a share page or eval recording (`onSelect` alone): always detailed, so just Table |
 *     Timeline. Replay and Fleet are signed-in routes those pages do not have.
 */
export function ConversationTabs({
  threadId, active, spans, onSelect, right, mode, onMode,
}: {
  threadId: string;
  /** `null`: the page is showing the conversation view, so no tab is the active one. */
  active: ConvView | null;
  spans: number;
  onSelect?: (view: "table" | "timeline") => void;
  right?: ReactNode;
  mode?: ViewMode | null;
  onMode?: (mode: ViewMode) => void;
}) {
  const base = `/sessions/${encodeURIComponent(threadId)}`;
  const cls = (v: ConvView) => clsx(TAB, active === v ? "text-fg" : "text-fg-faint hover:text-fg-muted");
  const timeline = <>Timeline <span className="font-mono text-[11px] text-fg-faint">{spans}</span>{active === "timeline" && underline}</>;
  const embedded = !!onSelect && !onMode;
  return (
    <div className="flex flex-wrap items-center justify-between gap-1 border-b border-line">
      <div className="flex flex-wrap items-center gap-1">
        {embedded ? (
          <button onClick={() => onSelect("table")} className={cls("table")}>Table{active === "table" && underline}</button>
        ) : (
          <span className="mr-2">
            {onMode
              ? <ViewSwitch mode={active === "timeline" ? null : mode ?? null} onChange={onMode} />
              : <ViewSwitch mode={null} hrefFor={(m) => `${base}?view=${m}`} />}
          </span>
        )}
        {onSelect
          ? <button onClick={() => onSelect("timeline")} className={cls("timeline")}>{timeline}</button>
          : <Link href={`${base}?view=timeline`} className={cls("timeline")}>{timeline}</Link>}
        {!embedded && (
          <>
            <Link href={`${base}/replay`} className={cls("replay")}>▶ Replay{active === "replay" && underline}</Link>
            <Link href={`${base}/fleet`} className={cls("fleet")}>⌂ Fleet{active === "fleet" && underline}</Link>
          </>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">{right}</div>
    </div>
  );
}

/** Tracely's own grading of this conversation — status AND the way into it. */
export function EvalsPill({ threadId, verdict, link = true }: {
  threadId: string; verdict: "PASS" | "FAIL" | null; link?: boolean;
}) {
  if (!verdict) return null;
  const badge = (
    <Badge variant={verdictVariant(verdict)} dot>
      evals {verdict}{link ? " →" : ""}
    </Badge>
  );
  if (!link) return badge;
  return (
    <Link href={`/sessions/${encodeURIComponent(threadId)}/evals`}
      title="Open Tracely's evaluation of this conversation"
      className="transition-opacity hover:opacity-80">
      {badge}
    </Link>
  );
}
