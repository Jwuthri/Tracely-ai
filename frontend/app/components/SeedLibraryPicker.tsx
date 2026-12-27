"use client";

import clsx from "clsx";
import { useEffect, useId, useMemo, useState } from "react";
import {
  SEED_FILE_TYPES,
  importLibrarySeeds,
  librarySelection,
  listLibrarySeeds,
  uploadSeedFiles,
  type AuditSeed,
  type LibrarySeed,
} from "@/app/lib/audits";
import { FIELD } from "./AuditOptions";

const LABEL = "text-[13px] font-medium text-fg";

// Search reads a topic as the chips show it: case and "_" vs " " do not matter ("weird OOD").
const searchable = (text: string) => text.toLowerCase().replaceAll("_", " ");

function failure(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={on}
            className={clsx("rounded-md border px-2 py-0.5 text-[12px] transition-colors",
              on ? "border-signal/50 bg-signal/10 text-fg" : "border-line text-fg-muted hover:border-line-bright hover:text-fg")}>
      {children}
    </button>
  );
}

/** Import seeds from Petri's library: any number of topics, and single seeds picked from a
 *  searchable list — 15 seeds carry no topic, so the list is the only way to them. Topics and
 *  picked seeds combine as the server combines them: the picked seeds that carry one of the
 *  topics. The button counts what will be added, so that rule never surprises. */
export function SeedLibraryPicker({ auditId, tags, have, onImported }: {
  auditId: string;
  tags: { tag: string; count: number }[];
  // Petri ids the audit already holds: the server skips them, so the list marks them.
  have: string[];
  onImported: (seeds: AuditSeed[]) => void;
}) {
  const uid = useId();
  const [library, setLibrary] = useState<LibrarySeed[] | null>(null);
  const [allTopics, setAllTopics] = useState(false);
  const [chosenTags, setChosenTags] = useState<string[]>([]);
  const [ids, setIds] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    listLibrarySeeds()
      .then((l) => live && setLibrary(l))
      .catch((e) => live && setErr(failure(e, "Could not load the library.")));
    return () => { live = false; };
  }, []);

  const toggle = (list: string[], x: string) => (list.includes(x) ? list.filter((y) => y !== x) : [...list, x]);
  const shown = useMemo(() => {
    const q = searchable(query.trim());
    return (library ?? []).filter((s) =>
      (chosenTags.length === 0 || s.tags.some((t) => chosenTags.includes(t))) &&
      (!q || [s.id, s.first_line, ...s.tags].some((x) => searchable(x).includes(q))));
  }, [library, chosenTags, query]);
  // Null while the list is loading (or failed to): a topic import still works without it.
  const adding = library && librarySelection(library, chosenTags, ids).filter((s) => !have.includes(s.id)).length;

  async function submit() {
    setBusy(true);
    setErr(null);
    setNote(null);
    try {
      const added = await importLibrarySeeds(auditId, { tags: chosenTags, ids });
      if (added.length === 0) return setNote("Nothing new: those seeds are already in this audit.");
      setChosenTags([]);
      setIds([]);
      onImported(added);
    } catch (e) {
      setErr(failure(e, "Could not import seeds: the server is unreachable."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 border-b border-line bg-ink-900/40 px-4 py-3">
      <div>
        <div className={LABEL}>Topics</div>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {tags.filter((t, i) => allTopics || i < 5 || chosenTags.includes(t.tag)).map((t) => (
            <Chip key={t.tag} on={chosenTags.includes(t.tag)} onClick={() => setChosenTags((cur) => toggle(cur, t.tag))}>
              {t.tag.replaceAll("_", " ")} <span className="font-mono text-[10.5px] text-fg-muted">{t.count}</span>
            </Chip>
          ))}
          {tags.length > 5 && (
            <button type="button" aria-expanded={allTopics} onClick={() => setAllTopics((all) => !all)}
              className="rounded px-2 text-xs font-medium text-signal hover:underline">
              {allTopics ? "Show fewer" : `All ${tags.length} topics`}
            </button>
          )}
        </div>
      </div>
      <div>
        <label className={LABEL} htmlFor={`${uid}-search`}>{chosenTags.length ? "Narrow to single seeds" : "Or pick seeds"}</label>
        <input id={`${uid}-search`} type="search" className={clsx(FIELD, "mt-1.5 font-sans")} value={query}
               onChange={(e) => setQuery(e.target.value)} placeholder="Search by id, topic or text" />
        <ul className="mt-1.5 max-h-72 overflow-y-auto rounded-lg border border-line" aria-label="Library seeds">
          {library === null && !err && <li className="px-3 py-2 text-[12px] text-fg-muted">Loading the library…</li>}
          {library !== null && shown.length === 0 && <li className="px-3 py-2 text-[12px] text-fg-muted">No seed matches.</li>}
          {shown.map((s) => {
            const added = have.includes(s.id);
            return (
              <li key={s.id} className="border-b border-line/50 last:border-0">
                <label className={clsx("flex items-start gap-2.5 px-3 py-2", added ? "opacity-60" : "cursor-pointer hover:bg-hilite/[0.025]")}>
                  <input type="checkbox" className="mt-0.5" aria-label={s.id} disabled={added}
                         checked={added || ids.includes(s.id)} onChange={() => setIds((cur) => toggle(cur, s.id))} />
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    <span className="font-mono text-[11.5px] text-fg">{s.id}</span>
                    <span className="ml-2 font-mono text-[10.5px] text-fg-muted">
                      {added ? "in this audit" : s.tags.length ? s.tags.map((t) => t.replaceAll("_", " ")).join(", ") : "no topic"}
                    </span>
                    <span className="line-clamp-2 text-[12px] text-fg-muted" title={s.first_line}>{s.first_line}</span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <button className="btn-primary" disabled={busy || (chosenTags.length === 0 && ids.length === 0) || adding === 0} onClick={submit}>
          {busy ? "Importing…" : adding === null ? "Import" : `Import ${adding} seed${adding === 1 ? "" : "s"}`}
        </button>
        <span className="text-[12px] text-fg-muted">
          {chosenTags.length === 0
            ? "Petri's research seeds: best for auditing a model."
            : ids.length === 0
              ? "Every seed listed; tick some to import only those."
              : "Only the ticked seeds that carry one of the topics."}
        </span>
      </div>
      {note && <p className="text-[12px] text-fg-muted">{note}</p>}
      {err && <p role="alert" className="text-[12px] text-fail">{err}</p>}
    </div>
  );
}

/** Add seeds from files: Petri `.md` seed files, a `.zip` folder of them, or one dataset. */
export function SeedUpload({ auditId, onUploaded }: { auditId: string; onUploaded: (seeds: AuditSeed[]) => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  async function upload(list: FileList | null) {
    const files = Array.from(list ?? []);
    if (files.length === 0) return;
    setBusy(true);
    setErr(null);
    setNote(null);
    try {
      const added = await uploadSeedFiles(auditId, files);
      if (added.length === 0) return setNote("Nothing new: every seed in those files is already in this audit.");
      onUploaded(added);
    } catch (e) {
      setErr(failure(e, "Could not upload the seeds: the server is unreachable."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2 border-b border-line bg-ink-900/40 px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <label className={clsx("btn-primary", busy ? "pointer-events-none opacity-60" : "cursor-pointer")}>
          {busy ? "Uploading…" : "Choose files"}
          <input type="file" multiple accept={SEED_FILE_TYPES} className="sr-only" aria-label="Seed files" disabled={busy}
                 onChange={(e) => { void upload(e.target.files); e.target.value = ""; }} />
        </label>
        <span className="text-[12px] text-fg-muted">
          Petri <span className="font-mono">.md</span> seed files, a <span className="font-mono">.zip</span> folder of them, or
          one dataset (<span className="font-mono">.jsonl</span>, <span className="font-mono">.json</span>,{" "}
          <span className="font-mono">.csv</span>, or <span className="font-mono">.txt</span> with one seed per line).
        </span>
      </div>
      {note && <p className="text-[12px] text-fg-muted">{note}</p>}
      {err && <p role="alert" className="text-[12px] text-fail">{err}</p>}
    </div>
  );
}
