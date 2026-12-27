// Column definitions + static visual tokens for the trace table. No React, no I/O — these are the
// stable shape of the table (the dynamic metric columns get appended at runtime from `evaluators`).
// Extracted from TraceTable.tsx so the static layout is one short, readable file.
import type { SessionSort } from "../../lib/api";
import type { EvaluatorDef } from "../../lib/evaluators";

// ── shape ─────────────────────────────────────────────────────────────────────
export type Group = "C" | "M" | "S";

// `evaluator` marks a dynamic metric column (one per evaluator row, keyed by score_name);
// `tint` is its full-column color wash (header + body) so adjacent metrics read as
// distinct columns instead of one wide band.
export type MetricTint = { th: string; td: string };

export type Col = {
  key: string;
  label: string;
  group: Group;
  width: number;
  evaluator?: EvaluatorDef;
  tint?: MetricTint;
  // Detailed view aligns equivalent fields across row levels. The visibility
  // picker still uses the original per-level keys.
  fields?: Col[];
};

// ── tints + badges ────────────────────────────────────────────────────────────
// Cycled per metric column, TurnWise-style. Literal class strings (Tailwind JIT needs to see
// them in source); header gets the stronger wash, body cells a subtle one.
export const METRIC_TINTS: MetricTint[] = [
  { th: "bg-ok/15", td: "bg-ok/[0.06]" },
  { th: "bg-fail/15", td: "bg-fail/[0.06]" },
  { th: "bg-info/15", td: "bg-info/[0.06]" },
  { th: "bg-t_think/15", td: "bg-t_think/[0.06]" },
  { th: "bg-warn/15", td: "bg-warn/[0.06]" },
  { th: "bg-ok/15", td: "bg-ok/[0.06]" },
  { th: "bg-fuchsia-500/15", td: "bg-fuchsia-500/[0.06]" },
  { th: "bg-t_agent/15", td: "bg-t_agent/[0.06]" },
];

export const LEVEL_BADGE: Record<Group, string> = {
  C: "bg-info/20 text-info",
  M: "bg-ok/20 text-ok",
  S: "bg-t_think/20 text-t_think",
};

export const ROW_BG: Record<number, string> = {
  0: "bg-ink-800 border-l-transparent",
  1: "bg-ink-700/30 border-l-ok",
  2: "bg-ink-700/10 border-l-t_think",
};

// ── static layout tokens ──────────────────────────────────────────────────────
export const CTRL = { width: 40, minWidth: 20 };
export const HEAD_TH =
  "text-left text-[13px] font-medium text-fg-muted px-2 sm:px-3 py-3 first:pl-2 sm:first:pl-4 whitespace-nowrap";

// Persisted view preferences (hidden columns). The full-width toggle lives in ../../lib/useWide so
// the Timeline + Evaluations tabs share one Enlarge/Concise control with the table.
export const PREFS_KEY = "tracely.traceTable.prefs";

// Canonical span types — mirrors backend/tracely/otel/mapping.py:_KNOWN_TYPES (+ SUBAGENT from the
// TypeChip map). The Types filter menu always lists these so the preference is truly global —
// otherwise the menu changes per trace and users can't pre-hide CHAIN/THINKING on traces that
// haven't been opened yet. Ordered most-useful-to-filter first; unknown types found in data are
// appended.
export const KNOWN_SPAN_TYPES = [
  "AGENT",
  "SUBAGENT",
  "DELEGATE",
  "GENERATION",
  "TOOL",
  "SKILL",
  "THINKING",
  "CHAIN",
  "RETRIEVER",
  "EMBEDDING",
  "GUARDRAIL",
  "EVALUATOR",
  "EVENT",
  "SPAN",
] as const;

// ── default column set ────────────────────────────────────────────────────────
// The static C/M/S columns; the runtime evaluator columns get appended in TraceTable's `allColumns`
// memo. Order matters — it's the left-to-right order in the rendered table.
export const COLUMNS: Col[] = [
  { key: "conversation", label: "Conversation", group: "C", width: 320 },
  { key: "cagent",       label: "Agent",        group: "C", width: 140 },
  { key: "ctime",        label: "Datetime",     group: "C", width: 160 },
  { key: "cdur",         label: "Duration",     group: "C", width: 96 },
  { key: "crsummary", label: "Rolling summary", group: "C", width: 280 },
  { key: "cmeta", label: "Metadata", group: "C", width: 200 },
  { key: "cusage", label: "Usage", group: "C", width: 180 },
  { key: "role", label: "Role", group: "M", width: 110 },
  { key: "mindex", label: "#", group: "M", width: 56 },
  { key: "mtime", label: "Datetime", group: "M", width: 160 },
  { key: "mdur",  label: "Duration", group: "M", width: 96 },
  { key: "content", label: "Content", group: "M", width: 420 },
  { key: "mstate", label: "State Δ", group: "M", width: 240 },
  { key: "mrsummary", label: "Rolling summary", group: "M", width: 240 },
  { key: "musage", label: "Usage", group: "M", width: 180 },
  { key: "sindex", label: "#", group: "S", width: 56 },
  { key: "type", label: "Type", group: "S", width: 120 },
  { key: "stime", label: "Datetime", group: "S", width: 160 },
  { key: "sdur", label: "Duration", group: "S", width: 96 },
  { key: "agent", label: "Agent", group: "S", width: 120 },
  { key: "model", label: "Model", group: "S", width: 120 },
  { key: "name", label: "Name", group: "S", width: 170 },
  { key: "input", label: "Input", group: "S", width: 240 },
  { key: "output", label: "Output", group: "S", width: 240 },
  { key: "sstate", label: "State Δ", group: "S", width: 240 },
  { key: "srsummary", label: "Rolling summary", group: "S", width: 240 },
  { key: "susage", label: "Usage", group: "S", width: 180 },
];

// In a pre-expanded trace, separate C/M/S groups leave the first screenful
// of every message and step empty. Share the axes and keep evaluators distinct.
const DETAIL_LAYOUT = [
  ["activity", "Activity", 440, ["conversation", "mindex", "role", "content", "sindex", "type", "name"]],
  ["time", "Datetime", 168, ["ctime", "mtime", "stime"]],
  ["duration", "Duration", 110, ["cdur", "mdur", "sdur"]],
  ["actor", "Agent", 140, ["cagent", "agent"]],
  ["usage", "Usage", 220, ["cusage", "musage", "susage"]],
  ["state", "State Δ", 240, ["mstate", "sstate"]],
  ["summary", "Rolling summary", 240, ["crsummary", "mrsummary", "srsummary"]],
] as const;

export function detailColumns(visible: Col[]): Col[] {
  const remaining = new Map(visible.map(c => [c.key, c]));
  const combined: Col[] = [];
  for (const [key, label, width, keys] of DETAIL_LAYOUT) {
    const fields: Col[] = [];
    for (const field of keys) {
      const col = remaining.get(field);
      if (col) fields.push(col);
      remaining.delete(field);
    }
    if (fields.length) combined.push({ key, label, width, group: fields[0].group, fields });
  }
  return [...combined, ...remaining.values()];
}

// Which headers are clickable, and the server-side sort each one asks for (mirrors
// `async_reader.SESSION_SORTS`). C-group only, for two reasons: the list is a page of
// *conversations*, so only a C column has something global to order by — and the S rows are a
// parent/child span tree that any reordering would flatten into nonsense. `ctime` renders
// `first_ts`, so it sorts on when the conversation STARTED, not on last activity.
export const SORTABLE: Record<string, SessionSort> = {
  ctime: "started",
  cdur: "duration",
  cusage: "tokens",
};
