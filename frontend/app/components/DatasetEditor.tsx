"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";

type Example = {
  input: unknown;
  expected: unknown;
  category?: string;
  review?: string;
  note?: string;
  split?: string;
};
type Diff = {
  total: number;
  changes: { kind: string; before: Example | null; after: Example | null; position: number }[];
};
const field = "w-full min-w-0 rounded-md border border-line bg-ink-900 p-2 text-sm text-fg";
const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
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
function Cell({
  value,
  onChange,
  label,
}: {
  value: unknown;
  onChange: (val: unknown) => void;
  label: string;
}) {
  const structured = typeof value !== "string" && value !== null;
  const [draft, setDraft] = useState(
    structured ? JSON.stringify(value) : value === null ? "" : String(value)
  );
  return (
    <textarea
      className={field}
      aria-label={label}
      placeholder={value === null ? "No reference" : undefined}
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
export function DatasetEditor({
  source,
  version = 0,
  latest = 0,
}: {
  source?: string;
  version?: number;
  latest?: number;
}) {
  const router = useRouter();
  const [rows, setRows] = useState<Example[]>([]);
  const [name, setName] = useState(source || "");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [page, setPage] = useState(0);
  const [revision, setRevision] = useState(0);
  const [file, setFile] = useState<File>();
  const [input, setInput] = useState("input"),
    [expected, setExpected] = useState("expected");
  const [diff, setDiff] = useState<Diff>();
  const [prior, setPrior] = useState(version - 1);
  const [offset, setOffset] = useState(0);
  const count = rows.filter((r) => r.review === "pending").length;
  const indices = rows.map((_, i) => i).filter((i) => !pending || rows[i].review === "pending");
  const start = Math.min(page, Math.max(0, Math.ceil(indices.length / 15) - 1)) * 15;
  async function perform(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load dataset");
    } finally {
      setBusy(false);
    }
  }
  function edit(i: number, patch: Partial<Example>) {
    setRows((old) => old.map((r, j) => (i === j ? { ...r, ...patch } : r)));
  }
  function begin() {
    void perform(async () => {
      const data = source
        ? (await request("/snapshot?" + new URLSearchParams({ name: source, version: String(version) }))).rows
        : [{ input: "", expected: null }];
      setRows(data);
      setPage(0);
      setPending(false);
      setName(source || "");
      setFile(undefined);
      setOpen(true);
      setDiff(undefined);
    });
  }
  function compare(before: number, skip: number) {
    void perform(async () => {
      const value = await request(
        "/diff?" +
          new URLSearchParams({
            name: source!,
            before: String(before),
            after: String(version),
            offset: String(skip),
          })
      );
      setDiff(value);
      setPrior(before);
      setOffset(skip);
    });
  }
  function save() {
    void perform(async () => {
      const value = await request("", {
        rows,
        name: name.trim(),
        base_version: name.trim() === source ? version : 0,
      });
      setOpen(false);
      router.push("/datasets?" + new URLSearchParams({ name: name.trim(), version: String(value.version) }));
      router.refresh();
    });
  }
  return (
    <div className="space-y-3">
      {!open && (
        <div className="flex flex-wrap items-center gap-3">
          {(!source || version === latest) && (
            <button disabled={busy} type="button" className="btn-primary" onClick={begin}>
              {source ? "Edit & review" : "+ New dataset"}
            </button>
          )}
          {version > 1 && (
            <>
              <select
                className={field + " max-w-36"}
                aria-label="Earlier version"
                value={prior}
                onChange={(e) => {
                  setPrior(Number(e.target.value));
                  setDiff(undefined);
                }}
              >
                {Array.from({ length: version - 1 }, (_, i) => (
                  <option key={i} value={i + 1}>
                    v{i + 1}
                  </option>
                ))}
              </select>
              <button
                className="btn-ghost"
                disabled={busy}
                onClick={() => (diff ? setDiff(undefined) : compare(prior, 0))}
              >
                {diff ? "Hide changes" : "Compare versions"}
              </button>
            </>
          )}
          {source && version !== latest && (
            <p className="text-xs text-fg-muted">Open v{latest} to edit the latest examples.</p>
          )}
        </div>
      )}
      {diff && (
        <div className="space-y-3">
          <p>
            {diff.total} changes · v{prior} → v{version}
          </p>
          {diff.changes.map((change, i) => (
            <div key={i} className="border-t border-line py-2">
              <p className="mb-2 font-medium">
                #{change.position + 1} · {change.kind}
              </p>
              <div className="grid gap-3 md:grid-cols-2">
                {[change.before, change.after].map((row, j) => (
                  <div key={j} className="min-w-0 rounded-md bg-ink-900 p-3">
                    <p className={j ? "text-ok" : "text-warn"}>{j ? "After" : "Before"}</p>
                    {row
                      ? Object.entries(row).map(([k, v]) => (
                          <p key={k} className="whitespace-pre-wrap break-words">
                            <span className="text-fg-muted">{k} · </span>
                            {show(v)}
                          </p>
                        ))
                      : "—"}
                  </div>
                ))}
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
      {open && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
          className="card space-y-4 p-4"
        >
          <div className="flex flex-wrap items-center gap-3">
            <label className="min-w-0 flex-1">
              Dataset name
              <input
                required
                maxLength={200}
                className={field + " mt-1"}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <button
              type="button"
              className="btn-ghost"
              onClick={() => {
                setOpen(false);
                setError("");
              }}
            >
              Cancel
            </button>
            <button className="btn-primary" disabled={busy || !rows.length || !name.trim()}>
              {busy ? "Working…" : "Save version"}
            </button>
          </div>
          <p className="text-xs text-fg-muted">
            Saving shares inputs, expected answers and annotations with the workspace. Previous versions stay
            available.
          </p>
          <details open={!source || undefined}>
            <summary className="cursor-pointer text-signal">Import CSV or JSONL</summary>
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <input
                aria-label="Dataset file"
                type="file"
                accept=".csv,.jsonl"
                className="max-w-full"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  setFile(f);
                  if (f && !name) setName(f.name.replace(/\.[^.]+$/, ""));
                }}
              />
              <label className="w-32">
                Input field
                <input className={field} value={input} onChange={(e) => setInput(e.target.value)} />
              </label>
              <label className="w-32">
                Expected field
                <input className={field} value={expected} onChange={(e) => setExpected(e.target.value)} />
              </label>
              <button
                type="button"
                className="btn-ghost"
                disabled={!file || busy}
                onClick={() =>
                  void perform(async () => {
                    if (!file || file.size > 10000000) throw Error("Choose a file up to 10 MB.");
                    const added = await request("/preview", {
                      format: file.name.toLowerCase().endsWith(".csv") ? "csv" : "jsonl",
                      content: await file.text(),
                      input_key: input,
                      expected_key: expected,
                    });
                    const current =
                      !source &&
                      rows.length === 1 &&
                      Object.keys(rows[0]).length === 2 &&
                      rows[0].input === "" &&
                      rows[0].expected === null
                        ? []
                        : rows;
                    setRows([...current, ...added]);
                    setRevision(revision + 1);
                    setPage(Math.floor(current.length / 15));
                    setPending(false);
                  })
                }
              >
                Import into draft
              </button>
            </div>
            <p className="mt-2 text-xs text-fg-muted">
              Import sends the file to your server for parsing. Review rows before saving.
            </p>
          </details>
          <div className="flex flex-wrap items-center gap-4">
            <strong>{rows.length} examples</strong>
            <label>
              <input
                type="checkbox"
                checked={pending}
                onChange={(e) => {
                  setPending(e.target.checked);
                  setPage(0);
                }}
              />{" "}
              Pending review ({count})
            </label>
            <button
              type="button"
              className="ml-auto text-signal"
              onClick={() => {
                setPending(false);
                setPage(Math.floor(rows.length / 15));
                setRows([...rows, { input: "", expected: null }]);
              }}
            >
              + Add row
            </button>
          </div>
          {indices.slice(start, start + 15).map((i) => (
            <div
              key={revision + "-" + i}
              className="grid gap-2 border-t border-line py-3 md:grid-cols-[2rem_1fr_1fr_9rem]"
            >
              <span className="text-xs text-fg-muted">#{i + 1}</span>
              <label>
                Input
                <Cell
                  value={rows[i].input}
                  label={"Input " + (i + 1)}
                  onChange={(input) => edit(i, { input })}
                />
              </label>
              <label>
                Expected
                <Cell
                  value={rows[i].expected}
                  label={"Expected " + (i + 1)}
                  onChange={(expected) => edit(i, { expected })}
                />
              </label>
              <div className="space-y-1">
                <input
                  className={field}
                  maxLength={100}
                  placeholder="Category"
                  aria-label={"Category " + (i + 1)}
                  value={rows[i].category || ""}
                  onChange={(e) => edit(i, { category: e.target.value })}
                />
                <select
                  className={field}
                  aria-label={"Split " + (i + 1)}
                  value={rows[i].split || ""}
                  onChange={(e) => edit(i, { split: e.target.value })}
                >
                  <option value="">No split</option>
                  {["train", "validation", "test"].map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap gap-2 md:col-start-2 md:col-span-3">
                <input
                  className={field + " flex-1 basis-40"}
                  placeholder="Reviewer note"
                  aria-label={"Reviewer note " + (i + 1)}
                  maxLength={2000}
                  value={rows[i].note || ""}
                  onChange={(e) => edit(i, { note: e.target.value })}
                />
                <select
                  className={field + " max-w-36"}
                  aria-label={"Review " + (i + 1)}
                  value={rows[i].review || ""}
                  onChange={(e) => edit(i, { review: e.target.value })}
                >
                  <option value="">Unmarked</option>
                  {["pending", "approved", "rejected"].map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
                <button
                  type="button"
                  className="text-fail"
                  onClick={() => {
                    setRows(rows.filter((_, j) => i !== j));
                    setRevision(revision + 1);
                  }}
                >
                  Remove
                </button>
              </div>
            </div>
          ))}
          {pending && !indices.length && <p>No pending examples.</p>}
          <div className="flex gap-3 text-signal">
            {start > 0 && (
              <button type="button" onClick={() => setPage(start / 15 - 1)}>
                ← Previous
              </button>
            )}
            {start + 15 < indices.length && (
              <button type="button" onClick={() => setPage(start / 15 + 1)}>
                Next →
              </button>
            )}
          </div>
        </form>
      )}
      {error && (
        <p role="alert" className="text-fail">
          {error}
        </p>
      )}
    </div>
  );
}
