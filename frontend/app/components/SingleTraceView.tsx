"use client";

import clsx from "clsx";
import { useEffect, useMemo, useState } from "react";
import type { ConvNode, SpanOut } from "../lib/api";
import { useTraceView } from "../lib/useTraceView";
import { useWide, WideToggle, WIDE_STYLE } from "../lib/useWide";
import { ConversationView } from "./chat-view/ConversationView";
import { revealTurn, ViewSwitch } from "./chat-view/ViewSwitch";
import { AgentsSidePanel } from "./AgentsSidePanel";
import { StateIcon, StatePanel } from "./StatePanel";
import { spanHasState } from "./state-fold";
import { TraceTable } from "./TraceTable";
import { TraceRecording } from "./SessionRecording";
import { Waterfall } from "./Waterfall";
import { Badge, verdictVariant } from "./ui";

// One trace = a single-turn conversation, shown two ways. Conversation is the turn as a chat.
// Detailed is the hierarchical table — evaluation results live INSIDE it as metric columns (with
// per-row/per-column Run buttons), so there is no separate Evaluations tab — with the waterfall
// timeline as its alternate lens.
export function SingleTraceView({
  conv,
  spans,
  verdict,
  urlView,
}: {
  conv: ConvNode;
  spans: SpanOut[];
  verdict: string | null;
  /** The page's `?view=` — conversation | detailed | timeline. Overrides the stored choice. */
  urlView?: string;
}) {
  const { view, setMode, setTab } = useTraceView(urlView);
  const chat = view?.mode === "conversation";
  const detailed = view?.mode === "detailed";
  const tab = view?.tab ?? "table";
  const [focusTurn, setFocusTurn] = useState<string | null>(null);
  useEffect(() => {
    if (!focusTurn || view?.mode !== "detailed") return;
    revealTurn(focusTurn);
    setFocusTurn(null);
  }, [focusTurn, view]);
  const [wide, setWide] = useWide();
  const [showAgents, setShowAgents] = useState(false);
  const [showState, setShowState] = useState(false);
  const hasState = useMemo(() => spans.some(spanHasState), [spans]);
  return (
    <div className="space-y-4">
      <TraceRecording spans={spans} />
      <div className="flex flex-wrap items-center justify-between gap-1 border-b border-line">
        <div className="flex flex-wrap items-center gap-1">
          <span className="mr-2"><ViewSwitch mode={view?.mode ?? null} onChange={setMode} /></span>
          {detailed && (
            <>
              <TabButton active={tab === "table"} onClick={() => setTab("table")}>
                Table
              </TabButton>
              <TabButton active={tab === "timeline"} onClick={() => setTab("timeline")}>
                Timeline <span className="font-mono text-[11px] text-fg-faint">{spans.length}</span>
              </TabButton>
            </>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2 py-1.5">
          {verdict && (
            <Badge variant={verdictVariant(verdict)} dot>
              evals {verdict}
            </Badge>
          )}
          {/* State, Agents and Enlarge belong to the detailed view; the chat keeps the verdict. */}
          {detailed && hasState && (
            <button
              onClick={() => setShowState(true)}
              title="Shared state threaded through this trace"
              className="btn-ghost"
            >
              <StateIcon />
              State
            </button>
          )}
          {detailed && (
            <button
              onClick={() => setShowAgents(true)}
              title="Agents & tools in this trace"
              className="btn-ghost"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none">
                <rect x="4" y="8" width="16" height="11" rx="2.5" stroke="currentColor" strokeWidth="1.7" />
                <path d="M12 4v4M9 13h.01M15 13h.01" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
                <circle cx="12" cy="3.5" r="1.2" fill="currentColor" />
              </svg>
              Agents
            </button>
          )}
          {detailed && <WideToggle wide={wide} onToggle={() => setWide(!wide)} />}
        </div>
      </div>
      {chat && (
        <ConversationView
          conv={conv}
          turns={conv.turnsData ?? []}
          onOpenDetailed={(traceId) => {
            setFocusTurn(traceId ?? null);
            setTab("table"); // the table has the turn's row; a look at the steps, not a new default
          }}
        />
      )}
      {detailed && (
        <div style={wide ? WIDE_STYLE : undefined} className="transition-[width,margin] duration-200">
          {tab === "table" && <TraceTable conversations={[conv]} embedded />}
          {tab === "timeline" && <Waterfall spans={spans} />}
        </div>
      )}
      {showAgents && (
        <AgentsSidePanel threadId={conv.thread} onClose={() => setShowAgents(false)} />
      )}
      {showState && (
        <StatePanel threadId={conv.thread} spans={spans} onClose={() => setShowState(false)} />
      )}
    </div>
  );
}

const TAB_CLASS = "relative flex items-center gap-2 px-4 py-2.5 text-[13px] font-medium transition-colors";

export function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={clsx(TAB_CLASS, active ? "text-fg" : "text-fg-faint hover:text-fg-muted")}
    >
      {children}
      {active && <span className="absolute inset-x-3 -bottom-px h-0.5 rounded bg-signal" />}
    </button>
  );
}

