"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { columns, guess, isBlank, show, type Example } from "@/app/lib/datasets";

type Diff = {
  total: number;
  changes: { kind: string; before: Example | null; after: Example | null; position: number }[];
};
type Import = { content: string; format: "csv" | "jsonl"; names: string[]; input: string; expected: string };

const PAGE = 15;
const NO_COLUMN = "__none__";
const blank = (): Example => ({ input: "", expected: null });
const href = (name: string, version: number) =>
  "/datasets?" + new URLSearchParams({ name, version: String(version) });

async function request(path: string, body?: unknown) {
  const res = await fetch(
    "/api/datasets" + path,
    body
      ? { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }
      : { cache: "no-store" }
  );
  const value = await res.json();
  if (!res.ok)
    throw Error(typeof value.detail === "string" ? value.detail : "Check the file size and example fields.");
  return value;
}

/** Runs one request at a time and keeps its error message. */
function useRequest() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function perform(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }
  const alert = error && (
    <p role="alert" className="text-fail">
      {error}
    </p>
  );
  return { busy, perform, alert };
}

function Cell({
  value,
  onChange,
  label,
  placeholder,
}: {
  value: unknown;
  onChange: (val: unknown) => void;
  label: string;
  placeholder: string;
}) {
  const structured = typeof value !== "string" && value !== null;
  const [draft, setDraft] = useState(value === null ? "" : show(value));
  return (
    <textarea
      rows={1}
      className="input min-h-[38px] max-h-80 resize-y [field-sizing:content] supports-[field-sizing:content]:resize-none"
      aria-label={label}
      placeholder={placeholder}
      value={draft}
      onChange={(e) => {
        const el = e.currentTarget;
        setDraft(el.value);
        try {
          onChange(structured ? JSON.parse(el.value) : el.value);
          el.setCustomValidity("");
        } catch {
          el.setCustomValidity("Enter valid JSON");
        }
      }}
    />
  );
}

/** New dataset, or a new version of `source` when one is given. */
export function DatasetEditor({
  source,
  version = 0,
  initial,
  cancel,
}: {
  source?: string;
  version?: number;
  initial?: Example[];
  cancel?: string;
}) {
  const router = useRouter();
  const { busy, perform, alert } = useRequest();
  const [rows, setRows] = useState<Example[]>(initial ?? [blank()]);
  const [name, setName] = useState(source || "");
  const [pending, setPending] = useState(false);
  const [page, setPage] = useState(0);
  const [revision, setRevision] = useState(0); // remounts the cells when row positions shift
  const [details, setDetails] = useState<number>();
  const [file, setFile] = useState<Import>();

  const count = rows.filter((r) => r.review === "pending").length;
  const filtering = pending && count > 0;
  const indices = rows.map((_, i) => i).filter((i) => !filtering || rows[i].review === "pending");
  const start = Math.min(page, Math.max(0, Math.ceil(indices.length / PAGE) - 1)) * PAGE;
  const filled = rows.filter((r) => !isBlank(r));
  const title = name.trim();

  function edit(i: number, patch: Partial<Example>) {
    setRows((old) => old.map((r, j) => (i === j ? { ...r, ...patch } : r)));
  }
  function replace(next: Example[], showPage: number) {
    setRows(next);
    setPage(showPage);
    setRevision((n) => n + 1);
    setDetails(undefined);
  }
  async function load({ content, format, input, expected }: Import) {
    const added: Example[] = await request("/preview", {
      content,
      format,
      input_key: input,
      expected_key: expected || NO_COLUMN,
    });
    replace([...filled, ...added], Math.floor(filled.length / PAGE));
    setPending(false);
    setFile(undefined);
  }
  function choose(f: File) {
    void perform(async () => {
      setFile(undefined);
      if (f.size > 10_000_000) throw Error("Choose a file up to 10 MB.");
      const format = f.name.toLowerCase().endsWith(".csv") ? "csv" : "jsonl";
      const content = await f.text();
      const names = columns(content, format);
      if (!title) setName(f.name.replace(/\.[^.]+$/, ""));
      // Only ask about columns when the names don't already say it.
      if (!names.length || (names.includes("input") && names.includes("expected")))
        await load({ content, format, names, input: "input", expected: "expected" });
      else setFile({ content, format, names, ...guess(names) });
    });
  }
  function save() {
    void perform(async () => {
      const value = await request("", {
        rows: filled,
        name: title,
        base_version: title === source ? version : 0,
      });
      router.push(href(title, value.version));
      router.refresh();
    });
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
      className="card space-y-5 p-5"
    >
      <div className="flex flex-wrap items-end gap-3">
        <label className="min-w-0 flex-1 basis-60 text-xs text-fg-muted">
          Name
          <input
            required
            maxLength={200}
            className="input mt-1"
            placeholder="Refund questions"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="btn-ghost relative cursor-pointer py-2 focus-within:border-signal/50">
          Import CSV or JSONL
          <input
            type="file"
            accept=".csv,.jsonl"
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = ""; // so the same file can be picked again
              if (f) choose(f);
            }}
          />
        </label>
      </div>

      {file && (
        <div className="flex flex-wrap items-end gap-3 rounded-lg border border-line bg-ink-900 p-3">
          {(["input", "expected"] as const).map((key) => (
            <label key={key} className="min-w-0 flex-1 basis-40 text-xs text-fg-muted">
              {key === "input" ? "Input column" : "Expected answer column"}
              <select
                className="input mt-1"
                value={file[key]}
                onChange={(e) => setFile({ ...file, [key]: e.target.value })}
              >
                {key === "expected" && <option value="">None</option>}
                {file.names.map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
          ))}
          <button type="button" className="btn-ghost py-2" onClick={() => setFile(undefined)}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-primary"
            disabled={busy}
            onClick={() => void perform(() => load(file))}
          >
            Import
          </button>
        </div>
      )}

      <div className="space-y-2">
        <div className="hidden gap-3 pl-8 pr-16 text-xs text-fg-muted sm:grid sm:grid-cols-2">
          <span>Input</span>
          <span>Expected answer (optional)</span>
        </div>
        {indices.slice(start, start + PAGE).map((i) => {
          const row = rows[i];
          const n = i + 1;
          const tags = [row.category, row.split, row.review !== "pending" && row.review, row.note];
          return (
            <div key={revision + "-" + i} className="space-y-2">
              <div className="flex items-start gap-3">
                <span className="w-5 shrink-0 pt-2.5 text-right text-xs text-fg-faint">{n}</span>
                <div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-2 sm:gap-3">
                  <Cell
                    value={row.input}
                    label={"Input " + n}
                    placeholder="What you send to the agent"
                    onChange={(input) => edit(i, { input })}
                  />
                  <Cell
                    value={row.expected}
                    label={"Expected " + n}
                    placeholder="What it should answer"
                    onChange={(v) => edit(i, { expected: v === "" ? null : v })}
                  />
                </div>
                <div className="flex w-[52px] shrink-0 pt-1 text-fg-muted">
                  <button
                    type="button"
                    className="h-7 w-[26px] rounded hover:text-fg"
                    aria-label={"Details " + n}
                    title="Category, split and review"
                    aria-expanded={details === i}
                    onClick={() => setDetails(details === i ? undefined : i)}
                  >
                    ⋯
                  </button>
                  <button
                    type="button"
                    className="h-7 w-[26px] rounded hover:text-fail"
                    aria-label={"Remove " + n}
                    title="Remove"
                    onClick={() => replace(rows.filter((_, j) => i !== j), page)}
                  >
                    ✕
                  </button>
                </div>
              </div>
              {details === i ? (
                <div className="ml-8 mr-16 grid gap-2 sm:grid-cols-3">
                  <input
                    className="input"
                    maxLength={100}
                    placeholder="Category"
                    aria-label={"Category " + n}
                    value={row.category || ""}
                    onChange={(e) => edit(i, { category: e.target.value })}
                  />
                  <select
                    className="input"
                    aria-label={"Split " + n}
                    value={row.split || ""}
                    onChange={(e) => edit(i, { split: e.target.value })}
                  >
                    <option value="">No split</option>
                    <option value="train">Train</option>
                    <option value="validation">Validation</option>
                    <option value="test">Test</option>
                  </select>
                  <select
                    className="input"
                    aria-label={"Review " + n}
                    value={row.review || ""}
                    onChange={(e) => edit(i, { review: e.target.value })}
                  >
                    <option value="">No review status</option>
                    <option value="pending">Pending review</option>
                    <option value="approved">Approved</option>
                    <option value="rejected">Rejected</option>
                  </select>
                  <input
                    className="input sm:col-span-3"
                    placeholder="Note"
                    aria-label={"Note " + n}
                    maxLength={2000}
                    value={row.note || ""}
                    onChange={(e) => edit(i, { note: e.target.value })}
                  />
                </div>
              ) : (
                (row.review === "pending" || tags.some(Boolean)) && (
                  <div className="ml-8 mr-16 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
                    {row.review === "pending" && (
                      <>
                        <span className="text-warn">Pending review</span>
                        <button
                          type="button"
                          className="text-ok hover:underline"
                          onClick={() => edit(i, { review: "approved" })}
                        >
                          Approve
                        </button>
                        <button
                          type="button"
                          className="text-fail hover:underline"
                          onClick={() => edit(i, { review: "rejected" })}
                        >
                          Reject
                        </button>
                      </>
                    )}
                    <span className="min-w-0 break-words">{tags.filter(Boolean).join(" · ")}</span>
                  </div>
                )
              )}
            </div>
          );
        })}
        <div className="flex flex-wrap items-center gap-4 pl-8 pt-1 text-signal">
          <button
            type="button"
            onClick={() => {
              setPending(false);
              setPage(Math.floor(rows.length / PAGE));
              setRows([...rows, blank()]);
            }}
          >
            + Add example
          </button>
          {count > 0 && (
            <label className="flex items-center gap-1.5 text-fg-muted">
              <input
                type="checkbox"
                checked={filtering}
                onChange={(e) => {
                  setPending(e.target.checked);
                  setPage(0);
                }}
              />
              Only pending review ({count})
            </label>
          )}
          {indices.length > PAGE && (
            <span className="ml-auto flex items-center gap-3 pr-16">
              <button
                type="button"
                className="disabled:opacity-40"
                disabled={!start}
                onClick={() => setPage(start / PAGE - 1)}
              >
                ← Previous
              </button>
              <span className="text-xs text-fg-muted">
                {start + 1}–{Math.min(start + PAGE, indices.length)} of {indices.length}
              </span>
              <button
                type="button"
                className="disabled:opacity-40"
                disabled={start + PAGE >= indices.length}
                onClick={() => setPage(start / PAGE + 1)}
              >
                Next →
              </button>
            </span>
          )}
        </div>
      </div>

      {alert}
      <footer className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
        <p className="mr-auto text-xs text-fg-muted">
          {filled.length} {filled.length === 1 ? "example" : "examples"} · Visible to everyone in this workspace
        </p>
        {cancel && (
          <Link className="btn-ghost py-2" href={cancel}>
            Cancel
          </Link>
        )}
        <button className="btn-primary" disabled={busy || !filled.length || !title}>
          {busy ? "Working…" : title === source ? "Save as v" + (version + 1) : "Create dataset"}
        </button>
      </footer>
    </form>
  );
}

/** Switch between saved versions and see what changed since an earlier one. */
export function DatasetVersions({ name, version, latest }: { name: string; version: number; latest: number }) {
  const router = useRouter();
  const { busy, perform, alert } = useRequest();
  const [diff, setDiff] = useState<Diff>();
  const [prior, setPrior] = useState(version - 1);
  const [offset, setOffset] = useState(0);
  const options = (n: number) =>
    Array.from({ length: n }, (_, i) => (
      <option key={i} value={n - i}>
        v{n - i}
      </option>
    ));
  function compare(before: number, skip: number) {
    void perform(async () => {
      setDiff(
        await request(
          "/diff?" +
            new URLSearchParams({ name, before: String(before), after: String(version), offset: String(skip) })
        )
      );
      setPrior(before);
      setOffset(skip);
    });
  }
  if (latest < 2) return null;
  return (
    <>
      <select
        className="input !w-auto"
        aria-label="Version"
        value={version}
        onChange={(e) => router.push(href(name, Number(e.target.value)))}
      >
        {options(latest)}
      </select>
      {version > 1 && (
        <button
          className="btn-ghost py-2"
          disabled={busy}
          onClick={() => (diff ? setDiff(undefined) : compare(prior, 0))}
        >
          {diff ? "Hide changes" : "What changed?"}
        </button>
      )}
      {alert}
      {diff && (
        <div className="order-last basis-full space-y-3 border-t border-line pt-3">
          <p className="flex items-center gap-2">
            {diff.total} {diff.total === 1 ? "change" : "changes"} since
            <select
              className="input !w-auto py-1"
              aria-label="Compare with"
              value={prior}
              disabled={busy}
              onChange={(e) => compare(Number(e.target.value), 0)}
            >
              {options(version - 1)}
            </select>
          </p>
          {diff.changes.map((change, i) => (
            <div key={i} className="space-y-2">
              <p className="text-xs text-fg-muted">
                #{change.position + 1} · {change.kind}
              </p>
              <div className="grid gap-3 sm:grid-cols-2">
                {[change.before, change.after].map(
                  (row, j) =>
                    row && (
                      <div key={j} className="min-w-0 rounded-md bg-ink-900 p-3">
                        <p className={"text-xs " + (j ? "text-ok" : "text-warn")}>{j ? "After" : "Before"}</p>
                        {Object.entries(row).map(([k, v]) => (
                          <p key={k} className="whitespace-pre-wrap break-words">
                            <span className="text-fg-muted">{k} · </span>
                            {show(v)}
                          </p>
                        ))}
                      </div>
                    )
                )}
              </div>
            </div>
          ))}
          <div className="flex gap-3 text-signal">
            {offset > 0 && <button onClick={() => compare(prior, offset - 20)}>← Previous changes</button>}
            {offset + 20 < diff.total && (
              <button onClick={() => compare(prior, offset + 20)}>More changes →</button>
            )}
          </div>
        </div>
      )}
    </>
  );
}
