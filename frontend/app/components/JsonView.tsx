"use client";

import clsx from "clsx";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode, type SVGProps } from "react";
import { createPortal } from "react-dom";

// Lightweight JSON syntax highlighter (shared by the trace table, the timeline span panel, and the
// attributes list) — object keys, string values, numbers, and booleans/null each get a distinct
// color. Operates on already-pretty-printed text so whitespace/indentation is preserved verbatim.
export function HighlightedJson({ text }: { text: string }) {
  const out: ReactNode[] = [];
  const re = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1] !== undefined && m[2] !== undefined) {
      // "key":  -> key (fuchsia) + colon (slate)
      out.push(<span key={i++} className="text-syn-key">{m[1]}</span>);
      out.push(<span key={i++} className="text-fg-faint">{m[2]}</span>);
    } else if (m[1] !== undefined) {
      out.push(<span key={i++} className="text-syn-str">{m[1]}</span>); // string value
    } else if (m[3] !== undefined) {
      out.push(<span key={i++} className="text-syn-num">{m[3]}</span>); // true/false/null
    } else if (m[4] !== undefined) {
      out.push(<span key={i++} className="text-syn-bool">{m[4]}</span>); // number
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return <>{out}</>;
}

// Pretty-print any value to a highlighted string. Strings that are themselves JSON are parsed and
// re-indented; everything else is JSON.stringified. Returns null for empty/whitespace strings.
export function prettyJson(value: unknown): string | null {
  if (value == null) return null;
  if (typeof value === "string") {
    const t = value.trim();
    if (t === "") return null;
    if (t.startsWith("{") || t.startsWith("[")) {
      try {
        return JSON.stringify(JSON.parse(t), null, 2);
      } catch {
        return value; // not valid JSON — show as-is
      }
    }
    return value;
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

// ── interactive JSON viewer (pill → floating panel) ──────────────────────────────
// A collapsed pill that opens a portalled detail panel with syntax-highlighted JSON + Copy.
// Shared by the trace table cells, the timeline span panel, and the attributes list.
const svg = (p: SVGProps<SVGSVGElement>) => ({
  xmlns: "http://www.w3.org/2000/svg",
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  ...p,
});
const ChevronR = (p: SVGProps<SVGSVGElement>) => <svg {...svg(p)}><path d="m9 18 6-6-6-6" /></svg>;
const CopyIcon = (p: SVGProps<SVGSVGElement>) => (
  <svg {...svg(p)}><rect width="14" height="14" x="8" y="8" rx="2" /><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" /></svg>
);

type Accent = "cyan" | "fuchsia" | "amber" | "violet";
const ACCENT_BOX: Record<Accent, string> = {
  cyan: "bg-syn-str/15 text-syn-str",
  fuchsia: "bg-syn-key/15 text-syn-key",
  amber: "bg-syn-bool/15 text-syn-bool",
  violet: "bg-syn-num/15 text-syn-num",
};
export function IconBox({ accent, children }: { accent: Accent; children: ReactNode }) {
  return <div className={clsx("flex h-5 w-5 shrink-0 items-center justify-center rounded", ACCENT_BOX[accent])}>{children}</div>;
}

// Floating detail panel (portal — escapes any overflow container): header + optional Copy + body.
export function FloatingPanel({
  anchor,
  onClose,
  icon,
  title,
  subtitle,
  copyText,
  children,
}: {
  anchor: DOMRect;
  onClose: () => void;
  icon: ReactNode;
  title: string;
  subtitle: string;
  copyText?: string;
  children: ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  if (typeof window === "undefined") return null;

  const W = Math.min(460, window.innerWidth - 24);
  let left = anchor.left;
  if (left + W > window.innerWidth - 12) left = window.innerWidth - W - 12;
  if (left < 12) left = 12;
  const roomBelow = window.innerHeight - anchor.bottom - 12;
  const above = roomBelow < 240 && anchor.top > roomBelow;
  const maxHeight = Math.min(460, above ? anchor.top - 12 : roomBelow);
  const pos: CSSProperties = above
    ? { left, bottom: window.innerHeight - anchor.top + 6 }
    : { left, top: anchor.bottom + 6 };

  async function copy() {
    if (!copyText) return;
    try {
      await navigator.clipboard.writeText(copyText);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* ignore */
    }
  }

  return createPortal(
    <>
      <div className="fixed inset-0 z-40" onClick={(e) => { e.stopPropagation(); onClose(); }} />
      <div className="fixed z-50 flex flex-col overflow-hidden rounded-lg border border-line bg-ink-900 shadow-pop" style={{ ...pos, width: W, maxHeight }}>
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line px-3 py-2">
          <div className="flex min-w-0 items-center gap-2">
            {icon}
            <div className="min-w-0 leading-tight">
              <div className="truncate text-xs font-medium capitalize text-fg">{title}</div>
              <div className="text-[10px] text-fg-faint">{subtitle}</div>
            </div>
          </div>
          {copyText && (
            <button onClick={copy} className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-fg transition-colors hover:bg-ink-700 hover:text-fg">
              <CopyIcon className="h-3 w-3" />
              {copied ? "Copied" : "Copy"}
            </button>
          )}
        </div>
        <div className="overflow-auto">{children}</div>
      </div>
    </>,
    document.body,
  );
}

// Collapsed pill that opens a floating panel. `panel` renders the panel given the anchor + close.
export function Pill({
  iconBox,
  compact,
  summary,
  badge,
  panel,
}: {
  iconBox: ReactNode;
  compact?: "opening" | "message";
  summary: ReactNode;
  badge?: ReactNode;
  panel: (anchor: DOMRect, onClose: () => void) => ReactNode;
}) {
  // An expanded trace can mount thousands of pills. Backdrop filters here overwhelm
  // the compositor and leave entire sections of the page unpainted on scroll.
  const btnRef = useRef<HTMLButtonElement>(null);
  const [rect, setRect] = useState<DOMRect | null>(null);
  return (
    <>
      <button
        ref={btnRef}
        onClick={() => setRect((r) => (r ? null : btnRef.current?.getBoundingClientRect() ?? null))}
        title={compact === "message" ? "Preview message" : compact ? "Preview opening message" : undefined}
        aria-expanded={!!rect}
        className={clsx("flex max-w-full items-center gap-2 rounded-md transition-colors", compact
          ? "min-w-0 flex-1 justify-between py-1 text-[13.5px] font-medium hover:underline"
          : "border border-line/50 bg-ink-700/60 px-2.5 py-1.5 text-xs hover:border-line-bright hover:bg-ink-700/80 hover:shadow-lg hover:shadow-ink-950/50")}
      >
        {!compact && iconBox}
        <span className={clsx("truncate", !compact && "font-mono text-fg/90")}>{summary}</span>
        {compact ? iconBox : (
          <>
            {badge}
            <span className={clsx("transition-transform duration-200", rect && "rotate-90")}>
              <ChevronR className="h-3.5 w-3.5 text-fg-faint" />
            </span>
          </>
        )}
      </button>
      {rect && panel(rect, () => setRect(null))}
    </>
  );
}

// A monospace JSON body for a floating panel.
function JsonPanelBody({ pretty }: { pretty: string }) {
  return (
    <pre className="whitespace-pre-wrap break-words p-3 font-mono text-[11px] leading-relaxed text-fg">
      <HighlightedJson text={pretty} />
    </pre>
  );
}

export function Plain({ text }: { text: string }) {
  return (
    <span className="block max-w-full truncate text-sm text-fg" title={text}>
      {text || "—"}
    </span>
  );
}

export function ExpandableText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button onClick={() => setOpen((o) => !o)} className="flex w-full items-start gap-1.5 rounded px-1 py-0.5 text-left transition-colors hover:bg-ink-600/40">
      <ChevronR className={clsx("mt-0.5 h-3 w-3 shrink-0 text-fg-faint transition-transform", open && "rotate-90")} />
      <span className={clsx("text-sm text-fg", open ? "whitespace-pre-wrap" : "line-clamp-2")}>{text}</span>
    </button>
  );
}

function ObjPreview({ obj }: { obj: Record<string, unknown> }) {
  const keys = Object.keys(obj);
  if (keys.length === 0) return <span className="text-fg-faint">{"{}"}</span>;
  const k = keys[0];
  const v = obj[k];
  const vs = typeof v === "string" ? v : JSON.stringify(v);
  const short = vs.length > 16 ? `${vs.slice(0, 16)}…` : vs;
  return (
    <span className="flex items-center gap-1">
      <span className="text-syn-key">{k}:</span>
      <span className="text-syn-str/80">&quot;{short}&quot;</span>
      {keys.length > 1 && <span className="text-fg-faint">+{keys.length - 1}</span>}
    </span>
  );
}

export function JsonPill({ raw }: { raw: string }) {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return <ExpandableText text={raw} />;
  }
  const isArr = Array.isArray(data);
  const isObj = data !== null && typeof data === "object" && !isArr;
  if (!isArr && !isObj) {
    const s = String(data);
    return s.length > 56 ? <ExpandableText text={s} /> : <Plain text={s} />;
  }
  const count = isArr ? (data as unknown[]).length : Object.keys(data as object).length;
  const pretty = JSON.stringify(data, null, 2);
  const accent: Accent = isArr ? "cyan" : "fuchsia";
  const glyph = isArr ? "[ ]" : "{ }";
  const icon = <IconBox accent={accent}><span className="text-[10px] font-bold">{glyph}</span></IconBox>;
  const summary = isArr ? (
    <span className="flex items-center gap-0.5">
      <span className="text-syn-num">[</span>
      <span className="text-[10px] font-medium text-syn-num/80">{count}</span>
      <span className="text-syn-num">]</span>
    </span>
  ) : (
    <ObjPreview obj={data as Record<string, unknown>} />
  );
  return (
    <Pill
      iconBox={icon}
      summary={summary}
      badge={<span className="rounded bg-ink-600/60 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-fg-muted">{count}</span>}
      panel={(a, c) => (
        <FloatingPanel anchor={a} onClose={c} icon={icon} title={isArr ? "array" : "object"} subtitle={`${count} ${isArr ? (count === 1 ? "item" : "items") : count === 1 ? "key" : "keys"}`} copyText={pretty}>
          <JsonPanelBody pretty={pretty} />
        </FloatingPanel>
      )}
    />
  );
}
