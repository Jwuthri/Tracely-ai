"use client";

import clsx from "clsx";
import { useMemo, useState, type ReactNode } from "react";
import type { ConvNode, FullTurn } from "../../lib/api";
import { fmtUsd } from "../../lib/usage";
import { CopyId } from "../CopyId";
import { HighlightedJson, prettyJson } from "../JsonView";
import { IconCheck, IconChevron, IconError, IconX } from "../icons";
import { fmtDateTime, fmtMs, fmtTokens } from "../trace-table/format";
import {
  chatSummary,
  clampText,
  conversationVerdict,
  toChat,
  type ChatPart,
  type ChatTurn,
  type Check,
  type MessageItem,
  type Step,
  type ToolItem,
  type Verdict,
} from "./bubbles";

/* A trace or a conversation as a chat: who said what, which model said it, which tools ran
   and who called them, how long each step took, and whether the turn passed. Tokens, cost and
   ids wait behind "Show details". It is the reading view; the detailed view (table, timeline)
   stays the working one, and every turn links across to it.

   Renders from the props the detailed view already has. What becomes a bubble, a caller or a
   step is decided in `bubbles.ts`; this file only draws it. */

// Text a reader needs (a model, a duration) is `fg-muted` or a type colour, never `fg-faint`:
// faint is about 3.4:1 on the dark canvas, fine for a label, too low for a number.
const META = "font-mono text-[10.5px] text-fg-muted";

/** The element a step scrolls to. Keys are unique within a turn; the trace id makes them so
 *  across the conversation. */
const domId = (traceId: string, key: string) => `chat-${traceId}-${key}`;

function reveal(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  el.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" });
  el.dataset.flash = "";
  window.setTimeout(() => delete el.dataset.flash, 1600);
}
// Marks the item a step pointed at, for a moment.
const FLASH = "rounded-lg transition-colors data-[flash]:bg-signal/[0.08]";

const INTERNAL: Record<string, string> = {
  eval: "This is one of Tracely's own runs: an evaluator grading a conversation. Below are the prompt it was given and what it answered, not a customer conversation.",
  sim: "This is one of Tracely's own runs: a scenario driving your agent. Below are the steps Tracely took, not a customer conversation.",
  assistant: "This is one of Tracely's own runs: the in-app assistant answering a question.",
  audit: "This is one of Tracely's own runs: an audit, where an attacker model probes a target model.",
};

export function ConversationView({
  conv,
  turns,
  onOpenDetailed,
}: {
  conv: ConvNode;
  turns: FullTurn[];
  /** Switch to the detailed view — at this turn, when one is given. */
  onOpenDetailed: (traceId?: string) => void;
}) {
  const chat = useMemo(() => toChat(turns), [turns]);
  const whole = useMemo(() => conversationVerdict(conv.scores ?? []), [conv.scores]);
  const [details, setDetails] = useState(false);
  const internalKind = chat.find((t) => t.internalKind)?.internalKind ?? "";
  const multi = chat.length > 1;
  const graded = whole.tone !== "none" || chat.some((t) => t.verdict.tone !== "none");

  return (
    <div className="mx-auto w-full max-w-[820px] space-y-6" data-testid="conversation-view">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-[12.5px] text-fg-muted">
          {chat.length === 0 ? "No turns were recorded." : multi ? chatSummary(chat) : "One turn, as a chat."}
          {chat.length > 0 && !graded && !internalKind && " No checks have run on it yet."}
        </p>
        <button
          onClick={() => setDetails((d) => !d)}
          aria-pressed={details}
          title="Token counts, cost and ids, and a link from each turn to the detailed view"
          className={clsx("btn-ghost", details && "border-signal/40 text-fg")}
        >
          {details ? "Hide details" : "Show details"}
        </button>
      </div>

      {internalKind && (
        <p className="rounded-lg border border-info/25 bg-info/[0.06] px-3 py-2 text-[12.5px] leading-relaxed text-fg-muted">
          {INTERNAL[internalKind] ?? "This is one of Tracely's own runs, not a customer conversation."}
        </p>
      )}

      {chat.map((turn) => (
        <Turn
          key={turn.traceId}
          turn={turn}
          multi={multi}
          details={details}
          onOpenDetailed={onOpenDetailed}
        />
      ))}

      {whole.tone !== "none" && (
        <section aria-label="Whole conversation" className="border-t border-line pt-4">
          <VerdictBlock verdict={whole} details={details} />
        </section>
      )}
    </div>
  );
}

// ── a turn ───────────────────────────────────────────────────────────────────────

function Turn({
  turn, multi, details, onOpenDetailed,
}: {
  turn: ChatTurn; multi: boolean; details: boolean; onOpenDetailed: (traceId?: string) => void;
}) {
  const d = turn.detail;
  // Tracely's own runs are not a user talking to an assistant; say what the two sides are.
  const labels = turn.internalKind ? { user: "Input", assistant: "Output" } : { user: "User", assistant: "Assistant" };
  return (
    <section aria-label={`Turn ${turn.n}`} className="space-y-3">
      {(multi || details) && (
        <div className="flex items-center gap-3 text-[11px] text-fg-faint">
          <span className="h-px flex-1 bg-line" />
          <span className="font-medium uppercase tracking-wider">Turn {turn.n}</span>
          {details && (
            <span className="flex flex-wrap items-center gap-x-2.5 font-mono text-[10.5px]">
              {d.at && <span>{fmtDateTime(d.at)}</span>}
              <span>{fmtMs(d.latencyMs)}</span>
              {d.tokens > 0 && <span>{fmtTokens(d.tokens)} tokens</span>}
              {d.cost > 0 && <span>{fmtUsd(d.cost)}</span>}
              <span>{d.steps} step{d.steps === 1 ? "" : "s"}</span>
              <CopyId value={turn.traceId} label="trace id" />
            </span>
          )}
          <span className="h-px flex-1 bg-line" />
        </div>
      )}

      {turn.items.map((item) =>
        item.kind === "message" ? (
          <Bubble key={item.key} id={domId(turn.traceId, item.key)} item={item} label={labels[item.role]} details={details} />
        ) : item.kind === "tool" ? (
          <ToolLine key={item.key} id={domId(turn.traceId, item.key)} item={item} details={details} />
        ) : (
          <p key={item.key} className="rounded-lg border border-dashed border-line px-3 py-2 text-[12.5px] text-fg-muted">
            {item.text}{" "}
            {item.offerDetailed && (
              <button onClick={() => onOpenDetailed(turn.traceId)} className="text-signal hover:underline">
                See its steps in the detailed view
              </button>
            )}
          </p>
        ),
      )}

      <StepsStrip turn={turn} details={details} />

      <VerdictBlock verdict={turn.verdict} details={details} />

      {details && (
        <button
          onClick={() => onOpenDetailed(turn.traceId)}
          className="text-[12px] text-fg-muted transition-colors hover:text-signal"
        >
          Open this turn in the detailed view →
        </button>
      )}
    </section>
  );
}

// ── bubbles ──────────────────────────────────────────────────────────────────────

function Bubble({ id, item, label, details }: { id: string; item: MessageItem; label: string; details: boolean }) {
  const user = item.role === "user";
  const d = item.detail;
  return (
    <div id={id} className={clsx("flex flex-col gap-1", FLASH, user ? "items-end" : "items-start")}>
      <div className="flex max-w-full flex-wrap items-center gap-x-2 px-1 text-[11px]">
        <span className="font-medium text-fg-muted">{label}</span>
        {item.model && (
          <span
            title="The model that wrote this"
            // No tinted fill: on its own 10% tint the light theme's model colour drops to ~4.0:1.
            className="min-w-0 max-w-full truncate rounded border border-t_llm/30 px-1.5 py-px font-mono text-[10.5px] text-t_llm"
          >
            {item.model}
          </span>
        )}
        {item.latencyMs != null && (
          <span title="How long this model call took" className={META}>{fmtMs(item.latencyMs)}</span>
        )}
        {details && (
          <span className={clsx("flex flex-wrap items-center gap-x-2.5", META)}>
            {d.tokens > 0 && <span>{fmtTokens(d.tokens)} tokens</span>}
            {d.cost > 0 && <span>{fmtUsd(d.cost)}</span>}
            {d.spanId && <CopyId value={d.spanId} label="span id" text="span" />}
          </span>
        )}
      </div>
      <div
        className={clsx(
          "min-w-0 max-w-[88%] space-y-2.5 rounded-2xl border px-4 py-2.5",
          user ? "rounded-br-md border-signal/25 bg-signal/10" : "rounded-bl-md border-line bg-ink-800/70",
        )}
      >
        {item.parts.map((part, i) => <PartView key={i} part={part} />)}
      </div>
    </div>
  );
}

// A file link comes from the trace's content: another site, or one of our own stored assets —
// never an arbitrary path on this origin.
const LINKABLE = /^(https?:\/\/|\/api\/audit-assets\/[0-9a-f]{64}$)/;

function PartView({ part }: { part: ChatPart }) {
  if (part.kind === "text") return <LongText text={part.text} />;
  if (part.kind === "image") return <ImagePart url={part.url} label={part.label} />;
  if (part.kind === "audio") {
    return (
      <div className="space-y-1">
        {part.url ? (
          <audio controls preload="none" src={part.url} className="h-9 w-full max-w-sm" aria-label={part.label} />
        ) : (
          <Chip>Audio clip — its sound was not stored with the trace</Chip>
        )}
        {part.transcript && <p className="text-[12.5px] italic text-fg-muted">“{part.transcript}”</p>}
      </div>
    );
  }
  if (part.kind === "file") {
    return part.url && LINKABLE.test(part.url) ? (
      <a href={part.url} target="_blank" rel="noopener noreferrer" className="inline-block">
        <Chip>File · {part.label} ↗</Chip>
      </a>
    ) : (
      <Chip>File · {part.label}</Chip>
    );
  }
  return <Code text={part.json} />;
}

function Chip({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex max-w-full items-center rounded-md border border-line bg-ink-700/60 px-2 py-1 text-[11.5px] text-fg-muted">
      <span className="truncate">{children}</span>
    </span>
  );
}

function ImagePart({ url, label }: { url: string; label: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <Chip>Image · {label} (could not be loaded)</Chip>;
  const img = (
    // eslint-disable-next-line @next/next/no-img-element -- a trace's own attachment: unknown size, any host
    <img
      src={url}
      alt={label}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setBroken(true)}
      className="max-h-64 max-w-full rounded-lg border border-line object-contain"
    />
  );
  // A data: URL is drawn but not linked — browsers refuse to open one as a page.
  return url.startsWith("data:") ? img : (
    <a href={url} target="_blank" rel="noopener noreferrer" title="Open the image">{img}</a>
  );
}

/** Message text. A long one opens collapsed, so one pasted document does not bury the chat. */
function LongText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const { head, hidden } = useMemo(() => clampText(text), [text]);
  return (
    <div>
      <p className="whitespace-pre-wrap break-words text-[13.5px] leading-relaxed text-fg">
        {open || hidden === 0 ? text : `${head}…`}
      </p>
      {hidden > 0 && (
        <button
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          className="mt-1.5 text-[12px] font-medium text-signal hover:underline"
        >
          {open ? "Show less" : `Show all (${hidden.toLocaleString("en-US")} more characters)`}
        </button>
      )}
    </div>
  );
}

/** Formatted JSON. Collapsed like long text: a large tool result or structured reply is
 *  thousands of highlighted tokens, and nobody reads it by scrolling a small box. */
function Code({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const { head, hidden } = useMemo(() => clampText(text), [text]);
  return (
    <div>
      <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line/60 bg-ink-900/50 p-2.5 font-mono text-[11.5px] leading-relaxed text-fg">
        <HighlightedJson text={open || hidden === 0 ? text : `${head}\n…`} />
      </pre>
      {hidden > 0 && (
        <button
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          className="mt-1.5 text-[12px] font-medium text-signal hover:underline"
        >
          {open ? "Show less" : `Show all (${hidden.toLocaleString("en-US")} more characters)`}
        </button>
      )}
    </div>
  );
}

// ── tool calls ───────────────────────────────────────────────────────────────────

function ToolLine({ id, item, details }: { id: string; item: ToolItem; details: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div id={id} className={FLASH}>
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="inline-flex max-w-full items-center gap-2 rounded-lg border border-line bg-ink-900/40 px-2.5 py-1.5 text-[12.5px] text-fg-muted transition-colors hover:border-line-bright hover:text-fg"
      >
        <IconChevron className={clsx("h-3 w-3 shrink-0 text-fg-faint transition-transform", open && "rotate-90")} />
        {/* Who called: the model call on record that asked for this tool. No such call, no name. */}
        {item.caller && <span className="truncate font-mono text-[12px] text-t_llm">{item.caller}</span>}
        <span>called</span>
        <code className="truncate font-mono text-[12px] text-t_tool">{item.name}</code>
        {item.failed && <span className="text-fail">· failed</span>}
        {item.latencyMs != null && <span title="How long the tool took" className={META}>{fmtMs(item.latencyMs)}</span>}
      </button>
      {open && (
        <div className="mt-1.5 space-y-2.5 rounded-lg border border-line bg-ink-900/40 p-3">
          <Field label="Arguments" value={item.args} />
          <Field label="Result" value={item.result} />
          {item.error && <p className="text-[12.5px] text-fail">{item.error}</p>}
          {details && (item.detail.spanId || item.detail.cost > 0) && (
            <div className={clsx("flex items-center gap-x-2.5", META)}>
              {item.detail.cost > 0 && <span>{fmtUsd(item.detail.cost)}</span>}
              {item.detail.spanId && <CopyId value={item.detail.spanId} label="span id" text="span" />}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── steps ────────────────────────────────────────────────────────────────────────

const pct = (fraction: number) => `${(fraction * 100).toFixed(2)}%`;
const ROW = "grid grid-cols-[minmax(0,13rem)_minmax(2.5rem,1fr)_auto] items-center gap-x-3 px-1.5 py-1";

/** A turn's model calls and tool runs as a small waterfall: what ran, in order, and what each
 *  took. A list with the durations as text — the bars only repeat them, so they are hidden from
 *  assistive tech. A step is a button when it has a bubble or a tool line to scroll to. */
function StepsStrip({ turn, details }: { turn: ChatTurn; details: boolean }) {
  const { steps, totalMs, otherMs, gaps, collapsed } = turn.steps;
  const [open, setOpen] = useState(!collapsed);
  if (steps.length === 0) return null;
  const slowest = steps.find((s) => s.slowest);
  return (
    <section aria-label={`Steps of turn ${turn.n}`} className="rounded-xl border border-line bg-ink-900/40 px-2 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2 px-1.5 text-[11.5px] text-fg-muted">
        <span>
          <span className="text-[10.5px] font-medium uppercase tracking-wider">Steps</span>
          {" · "}{steps.length} steps{" · "}{fmtMs(totalMs)}
          {!open && slowest && (
            <>{" · slowest: "}<span className="font-mono text-[11px] text-fg">{slowest.name}</span>{" "}{fmtMs(slowest.ms)}</>
          )}
        </span>
        {collapsed && (
          <button onClick={() => setOpen((o) => !o)} aria-expanded={open} className="text-[12px] font-medium text-signal hover:underline">
            {open ? "Hide steps" : "Show steps"}
          </button>
        )}
      </div>
      {open && (
        <ol className="mt-1.5">
          {steps.map((step) => (
            <li key={step.key}>
              <StepRow step={step} onReveal={step.target ? () => reveal(domId(turn.traceId, step.target)) : undefined} />
              {details && (
                <div className={clsx("flex flex-wrap items-center gap-x-2.5 px-1.5 pb-1", META)}>
                  {step.detail.tokens > 0 && <span>{fmtTokens(step.detail.tokens)} tokens</span>}
                  {step.detail.cost > 0 && <span>{fmtUsd(step.detail.cost)}</span>}
                  <CopyId value={step.detail.spanId} label="span id" text="span" />
                </div>
              )}
            </li>
          ))}
          {otherMs > 0 && (
            <li className={ROW} title="Time in this turn that no model call or tool accounts for">
              <span className="text-[12px] text-fg-muted">other</span>
              <span aria-hidden className="relative block h-1.5 rounded-full bg-hilite/[0.06]">
                {gaps.map((g, i) => (
                  <span key={i} className="absolute inset-y-0 rounded-full bg-fg-faint/50" style={{ left: pct(g.offset), width: pct(g.share) }} />
                ))}
              </span>
              <span className={META}>{fmtMs(otherMs)}</span>
            </li>
          )}
        </ol>
      )}
    </section>
  );
}

function StepRow({ step, onReveal }: { step: Step; onReveal?: () => void }) {
  const tool = step.kind === "tool";
  const row = (
    <>
      <span className="flex min-w-0 items-baseline gap-1.5 text-[12px] text-fg-muted">
        <span className="shrink-0">{tool ? "tool" : "model"}</span>
        <span className={clsx("truncate font-mono", tool ? "text-t_tool" : "text-t_llm")}>{step.name}</span>
      </span>
      <span aria-hidden className="relative block h-1.5 rounded-full bg-hilite/[0.06]">
        {step.ms != null && (
          <span
            className={clsx("absolute inset-y-0 rounded-full", step.failed ? "bg-fail/70" : tool ? "bg-t_tool/70" : "bg-t_llm/70")}
            style={{ left: pct(step.offset), width: `max(2px, ${pct(step.share)})` }}
          />
        )}
      </span>
      <span className={clsx("whitespace-nowrap", META)}>
        {step.ms != null ? fmtMs(step.ms) : "no duration"}
        {step.slowest && <span className="text-warn"> · slowest</span>}
        {step.failed && <span className="text-fail"> · failed</span>}
      </span>
    </>
  );
  return onReveal ? (
    <button
      onClick={onReveal}
      title={tool ? "Go to this tool call" : "Go to what this model call produced"}
      className={clsx(ROW, "w-full rounded-md text-left transition-colors hover:bg-hilite/[0.05]")}
    >
      {row}
    </button>
  ) : (
    <div className={ROW}>{row}</div>
  );
}

function Field({ label, value }: { label: string; value: string | null }) {
  const text = prettyJson(value);
  return (
    <div>
      <div className="mb-1 text-[10.5px] font-medium uppercase tracking-wider text-fg-faint">{label}</div>
      {text ? <Code text={text} /> : <p className="text-[12.5px] text-fg-faint">Nothing was recorded.</p>}
    </div>
  );
}

// ── verdict ──────────────────────────────────────────────────────────────────────

const TONE = {
  pass: { box: "border-ok/25 bg-ok/[0.05]", text: "text-ok", Icon: IconCheck },
  fail: { box: "border-fail/30 bg-fail/[0.05]", text: "text-fail", Icon: IconX },
};

function VerdictBlock({ verdict: v, details }: { verdict: Verdict; details: boolean }) {
  const [showPassed, setShowPassed] = useState(false);
  const tone = v.tone === "none" ? null : TONE[v.tone];
  if (!tone && !v.error && v.advisory.length === 0) return null;
  return (
    <div className="space-y-2">
      {/* An errored step is told apart from the verdict: checks decide pass or fail, and a turn
          can hit an error, recover, and pass. */}
      {v.error && (
        <div className="rounded-xl border border-warn/30 bg-warn/[0.05] px-3.5 py-2.5">
          <div className="flex items-center gap-2 text-[13px] font-medium text-warn">
            <IconError className="h-3.5 w-3.5 shrink-0" />
            A step in this turn reported an error
          </div>
          <p className="mt-1.5 break-words text-[12.5px] leading-relaxed text-fg-muted">{v.error}</p>
        </div>
      )}
      {tone && (
        <div className={clsx("rounded-xl border px-3.5 py-2.5", tone.box)}>
          <div className={clsx("flex items-center gap-2 text-[13px] font-medium", tone.text)}>
            <tone.Icon className="h-3.5 w-3.5 shrink-0" />
            {v.headline}
          </div>
          {v.failed.length > 0 && <CheckList checks={v.failed} details={details} />}
          {v.passed.length > 0 && v.tone === "fail" && (
            <p className="mt-2 text-[12px] text-fg-faint">
              {v.passed.length} other check{v.passed.length === 1 ? "" : "s"} passed.
            </p>
          )}
          {v.passed.length > 0 && v.tone === "pass" && (
            <>
              <button
                onClick={() => setShowPassed((s) => !s)}
                aria-expanded={showPassed}
                className="mt-1 text-[12px] text-fg-muted hover:text-fg"
              >
                {showPassed ? "Hide the checks" : "See the checks"}
              </button>
              {showPassed && <CheckList checks={v.passed} details={details} />}
            </>
          )}
        </div>
      )}
      {v.advisory.length > 0 && <Advisory checks={v.advisory} details={details} />}
    </div>
  );
}

function CheckList({ checks, details }: { checks: Check[]; details: boolean }) {
  return (
    <ul className="mt-2 space-y-2">
      {checks.map((c, i) => (
        <li key={`${c.name}:${i}`} className="text-[12.5px] leading-relaxed">
          <span className="font-medium text-fg">{c.name}</span>
          {details && c.value && <span className="ml-2 font-mono text-[11px] text-fg-faint">{c.value}</span>}
          <span className="block whitespace-pre-wrap break-words text-fg-muted">
            {c.why || "No reason was recorded."}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Advisory evaluators: they flag, they do not fail. Shown apart so the verdict stays one thing. */
function Advisory({ checks, details }: { checks: Check[]; details: boolean }) {
  return (
    <div className="rounded-xl border border-line px-3.5 py-2.5">
      <div className="text-[12.5px] font-medium text-fg-muted">
        Flagged, without failing the turn ({checks.length} advisory check{checks.length === 1 ? "" : "s"})
      </div>
      <CheckList checks={checks} details={details} />
    </div>
  );
}
