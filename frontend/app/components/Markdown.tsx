import { createElement, type ReactNode } from "react";

// Minimal, dependency-free Markdown renderer for previews (the project carries no markdown lib and
// hand-rolls its primitives). Builds React nodes — text is escaped by React, so there's no
// dangerouslySetInnerHTML / XSS surface.
//
// Block: fenced code, ATX headings, hr, blockquote, ordered/unordered lists, pipe tables, paragraphs.
// Inline: **bold**, *italic*, `code`, [links](url). Emphasis is ASTERISK-only — underscores are
// left literal so identifiers (tool_call_names, snake_case) in prompts don't get italicised.

type Props = {
  content: string;
  className?: string;
  renderAction?: (line: string) => ReactNode;
};

const INLINE_RE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*\n]+\*)|(\[[^\]]+\]\([^)]+\))/g;

function inline(text: string, keyp: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  INLINE_RE.lastIndex = 0;
  while ((m = INLINE_RE.exec(text)) !== null) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    const key = `${keyp}i${i++}`;
    if (m[1]) {
      out.push(
        <code key={key} className="rounded bg-hilite/[0.07] px-1 py-px font-mono text-[10.5px] text-fg">
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (m[2]) {
      out.push(<strong key={key} className="font-semibold text-fg">{tok.slice(2, -2)}</strong>);
    } else if (m[3]) {
      out.push(<em key={key}>{tok.slice(1, -1)}</em>);
    } else {
      const lm = /\[([^\]]+)\]\(([^)]+)\)/.exec(tok)!;
      // Trace messages are untrusted. Leave unsupported destinations as text.
      const href = lm[2].trim();
      out.push(/^(https?:\/\/|\/(?![\/\\])|#)/i.test(href) ? (
        <a key={key} href={href} target="_blank" rel="noreferrer" className="text-signal hover:underline">
          {lm[1]}
        </a>
      ) : tok);
    }
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// A paragraph keeps its internal single newlines as <br/> — prompt previews are line-oriented
// (User: … / Assistant: … on their own lines), so collapsing them to spaces reads worse.
function multiline(text: string, keyp: string, renderAction?: Props["renderAction"]): ReactNode[] {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  let hasAction = false;
  lines.forEach((ln, idx) => {
    if (idx > 0) out.push(<br key={`${keyp}br${idx}`} />);
    const action = renderAction?.(ln.trim());
    if (action) {
      hasAction = true;
      out.push(<span key={`${keyp}a${idx}`}>{action}</span>);
    } else out.push(...inline(ln, `${keyp}l${idx}`));
  });
  // A model may put directions in a sentence. Keep the sentence intact and
  // surface a single clear destination without turning a report into a wall of buttons.
  if (renderAction && !hasAction) {
    const links = Array.from(text.matchAll(INLINE_RE)).filter(match => match[4]);
    if (links.length === 1) {
      const action = renderAction(links[0][0]);
      if (action) out.push(<span className="block" key={`${keyp}action`}>{action}</span>);
    }
  }
  return out;
}

const HEAD_CLS = [
  "text-[13px] font-semibold text-fg mt-2.5 mb-1",
  "text-[12.5px] font-semibold text-fg mt-2 mb-1",
  "text-[12px] font-semibold text-fg-muted mt-1.5 mb-0.5",
  "text-[11.5px] font-semibold text-fg-muted mt-1.5 mb-0.5",
  "text-[11.5px] font-semibold text-fg-faint mt-1 mb-0.5",
  "text-[11px] font-semibold text-fg-faint mt-1 mb-0.5",
];

const SPECIAL = /^(```|#{1,6}\s|>\s?|\s*[-*+]\s+|\s*\d+\.\s+)/;
const HR = /^\s*([-*_])\1{2,}\s*$/;
const cells = (line: string) => line.trim().replace(/^\||(?<!\\)\|$/g, "").split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, "|"));

function tableHeader(lines: string[], i: number): boolean {
  const divider = lines[i + 1];
  if (!lines[i].includes("|") || !divider?.includes("|")) return false;
  const separators = cells(divider);
  return separators.every(c => /^:?-+:?$/.test(c)) && separators.length === cells(lines[i]).length;
}

// Keep single-line message buttons readable without building a document for
// every off-screen step. Only inspect a bounded prefix of the raw payload.
export function messagePreview(text: string, limit: number): string {
  const start = text.slice(0, 512).trimStart();
  const lines = start.split("\n", 2);
  const summary = tableHeader(lines, 0)
    ? "Table · " + cells(lines[0]).join(" · ")
    : start.replace(/^#{1,6}\s+/, "").replace(/\*\*([^*]+)\*\*|`([^`]+)`/g, "$1$2").replace(/\s+/g, " ");
  return summary.length > limit ? summary.slice(0, limit).trimEnd() + "…" : summary;
}

function parseBlocks(src: string, depth = 0, renderAction?: Props["renderAction"]): ReactNode[] {
  if (depth >= 10) return [src];
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let k = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (/^```/.test(line)) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++; // closing fence
      blocks.push(
        <pre
          key={k++}
          className="overflow-auto rounded-md border border-line bg-ink-950/70 p-2 font-mono text-[10.5px] leading-relaxed text-fg-muted"
        >
          {buf.join("\n")}
        </pre>,
      );
      continue;
    }

    if (line.trim() === "") {
      i++;
      continue;
    }

    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) {
      const level = h[1].length;
      blocks.push(
        createElement(
          `h${level}`,
          { key: k++, className: HEAD_CLS[level - 1] },
          inline(h[2], `h${k}`),
        ),
      );
      i++;
      continue;
    }

    if (HR.test(line)) {
      blocks.push(<hr key={k++} className="my-2.5 border-line" />);
      i++;
      continue;
    }

    if (/^>\s?/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      blocks.push(
        <blockquote key={k++} className="border-l-2 border-line pl-2.5 text-fg-faint">
          {parseBlocks(buf.join("\n"), depth + 1)}
        </blockquote>,
      );
      continue;
    }

    // GFM permits either outer pipe to be omitted. Require a matching
    // separator so a shell pipeline or a stray pipe remains ordinary text.
    if (tableHeader(lines, i)) {
      const head = cells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|") && !SPECIAL.test(lines[i])) {
        rows.push(cells(lines[i++]));
      }
      const tk = k++;
      blocks.push(
        <div key={tk} className="my-1.5 overflow-x-auto">
          <table className="w-full border-collapse text-left text-[11px] leading-snug text-fg-muted">
            <thead>
              <tr>
                {head.map((c, j) => (
                  <th scope="col" key={j} className="whitespace-nowrap border-b border-line px-1.5 py-1 font-semibold text-fg">
                    {inline(c, `th${tk}-${j}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>
                  {r.map((c, j) => (
                    <td key={j} className="border-b border-line/50 px-1.5 py-1 align-top">
                      {inline(c, `td${tk}-${ri}-${j}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    if (/^\s*[-*+]\s+/.test(line)) {
      const items: ReactNode[] = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(<li key={items.length}>{inline(lines[i].replace(/^\s*[-*+]\s+/, ""), `ul${k}-${items.length}`)}</li>);
        i++;
      }
      blocks.push(
        <ul key={k++} className="list-disc space-y-0.5 pl-4 text-[11px] leading-relaxed text-fg-muted">
          {items}
        </ul>,
      );
      continue;
    }

    if (/^\s*\d+\.\s+/.test(line)) {
      const items: ReactNode[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(<li key={items.length}>{inline(lines[i].replace(/^\s*\d+\.\s+/, ""), `ol${k}-${items.length}`)}</li>);
        i++;
      }
      blocks.push(
        <ol key={k++} className="list-decimal space-y-0.5 pl-4 text-[11px] leading-relaxed text-fg-muted">
          {items}
        </ol>,
      );
      continue;
    }

    // paragraph: gather consecutive plain lines
    const buf: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !SPECIAL.test(lines[i]) &&
      !HR.test(lines[i]) &&
      !tableHeader(lines, i)
    ) {
      buf.push(lines[i++]);
    }
    // An incomplete block marker (e.g. "# ") still has to advance the cursor.
    if (!buf.length) buf.push(lines[i++]);
    blocks.push(
      <p key={k++} className="text-[11px] leading-relaxed text-fg-muted">
        {multiline(buf.join("\n"), `p${k}`, renderAction)}
      </p>,
    );
  }

  return blocks;
}

export function Markdown({ content, className, renderAction }: Props) {
  return <div className={className}>{parseBlocks(content || "", 0, renderAction)}</div>;
}
