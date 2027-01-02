"use client";

import { useEffect, useMemo, useState } from "react";
import type { ConvNode, FullTurn } from "../lib/api";
import { useTraceView } from "../lib/useTraceView";
import { useWide, WideToggle, WIDE_STYLE } from "../lib/useWide";
import { ConversationView } from "./chat-view/ConversationView";
import { revealTurn } from "./chat-view/ViewSwitch";
import { AgentsSidePanel } from "./AgentsSidePanel";
import { StateIcon, StatePanel } from "./StatePanel";
import { spanHasState } from "./state-fold";
import { ConversationTabs, EvalsPill } from "./ConversationChrome";
import { TraceTable } from "./TraceTable";
import { TraceRecording } from "./SessionRecording";
import { Waterfall } from "./Waterfall";

// A whole multi-turn conversation, three ways:
//   • Conversation — the thread as a chat (messages, one line per tool call, the verdict in
//                    plain words). Offered only with `views`, on the real conversation page.
//   • Detailed     — the hierarchical conversation → message → step table (pre-expanded), with
//                    evaluation results as metric columns (run buttons per row/column)
//   • Timeline     — a waterfall across every span of every turn, with idle think-time between
//                    turns collapsed (so an hour-later reply doesn't render an hour of empty track)
export function SessionView({
  conv,
  turns,
  shared = false,
  views = false,
  urlView,
}: {
  conv: ConvNode;
  turns: FullTurn[];
  // Public share page: the visitor has no session, so hide the Agents panel (it fetches an authed
  // proxy). Everything else here renders from props; the table's optional fetches already
  // degrade to empty on a 401 rather than erroring.
  shared?: boolean;
  // Wear the full conversation chrome (Replay / Fleet tabs, evals link). Off by default: they
  // are routes of a real conversation, which an eval-level view or a share page does not have.
  views?: boolean;
  /** The page's `?view=` — conversation | detailed | timeline. Overrides the stored choice. */
  urlView?: string;
}) {
  const { view, setMode, setTab } = useTraceView(urlView, views);
  const chat = view?.mode === "conversation";
  const detailed = view?.mode === "detailed";
  const tab = view?.tab ?? "table";
  // "Open this turn in the detailed view": switch, then land on that turn's row.
  const [focusTurn, setFocusTurn] = useState<string | null>(null);
  useEffect(() => {
    if (!focusTurn || view?.mode !== "detailed") return;
    revealTurn(focusTurn);
    setFocusTurn(null);
  }, [focusTurn, view]);

  // Every span across all turns; the Waterfall compresses the idle gaps between turns.
  const allSpans = useMemo(
    () => turns.flatMap((t) => t.spans).sort((a, b) => new Date(a.start_time).getTime() - new Date(b.start_time).getTime()),
    [turns],
  );
  // Only offer the State drawer when there's state to show — an empty drawer is worse than no button.
  const hasState = useMemo(() => allSpans.some(spanHasState), [allSpans]);
  const totalScores = turns.reduce((a, t) => a + t.scores.length, 0) + (conv.scores?.length ?? 0);
  const anyFail =
    turns.some((t) => t.verdict === "FAIL" || t.failing === 1) ||
    (conv.scores ?? []).some((s) => s.verdict === "FAIL");
  const overallVerdict = anyFail ? "FAIL" : totalScores > 0 ? "PASS" : null;

  const [wide, setWide] = useWide();
  const [showAgents, setShowAgents] = useState(false);
  const [showState, setShowState] = useState(false);
  return (
    <div className="space-y-4">
      {!shared && views && <TraceRecording spans={allSpans} />}
      <ConversationTabs
        threadId={conv.thread}
        active={chat ? null : tab}
        spans={allSpans.length}
        onSelect={setTab}
        mode={view?.mode ?? null}
        onMode={views ? setMode : undefined}
        right={!detailed ? (
          // The chat keeps one thing up here: did it pass. State, Agents and Enlarge belong to
          // the detailed view (and wait for the view to be known, so they do not flash).
          <EvalsPill threadId={conv.thread} verdict={overallVerdict} link={!shared} />
        ) : (
          <>
            <EvalsPill threadId={conv.thread} verdict={overallVerdict} link={!shared} />
            {/* No fetch behind this one (it folds `allSpans`), so it works on the share page too. */}
            {hasState && (
              <button
                onClick={() => setShowState(true)}
                title="Shared state threaded through this conversation"
                className="btn-ghost"
              >
                <StateIcon />
                State
              </button>
            )}
            {!shared && (
              <button
                onClick={() => setShowAgents(true)}
                title="Agents & tools in this conversation"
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
            {/* State/Agents open drawers; the density toggle is a different kind of thing —
                identical chrome made all three read as one undifferentiated row. */}
            <span className="mx-0.5 hidden h-4 w-px bg-line min-[1485px]:block" />
            <WideToggle wide={wide} onToggle={() => setWide(!wide)} />
          </>
        )}
      />

      {showAgents && (
        <AgentsSidePanel threadId={conv.thread} onClose={() => setShowAgents(false)} />
      )}
      {showState && (
        <StatePanel threadId={conv.thread} spans={allSpans} onClose={() => setShowState(false)} />
      )}

      {chat && (
        <ConversationView
          conv={conv}
          turns={turns}
          onOpenDetailed={(traceId) => {
            setFocusTurn(traceId ?? null);
            setTab("table"); // the table has the turn's row; a look at one turn's steps, not a new default
          }}
        />
      )}
      {detailed && (
        <div style={wide ? WIDE_STYLE : undefined} className="transition-[width,margin] duration-200">
          {tab === "table" && <TraceTable conversations={[conv]} embedded shared={shared} />}
          {tab === "timeline" && (
            <Waterfall spans={allSpans} traceOf={shared ? undefined : (s) => turns.find((t) => t.spans.includes(s))?.trace_id} />
          )}
        </div>
      )}
    </div>
  );
}
