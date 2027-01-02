"use client";
import { useEffect, useState } from "react";
import { CopyId } from "./CopyId";
import { IconPlus } from "./icons";

type Key = { id: string; name: string; prefix: string; created_at: string; last_used_at: string | null };
const path = "/api/ingest-keys";

async function send(url: string, init: RequestInit) {
  const r = await fetch(url, init);
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Try again.");
  return data;
}

/** Name a key, create it and show its value once. Shared by Settings and the setup guide. */
export function NewIngestKey({ onCreated, label = "New key" }: { onCreated?: (key: Key) => void; label?: string }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const { key, ...item } = await send(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim() }),
      });
      setSecret(key);
      setOpen(false);
      setName("");
      onCreated?.(item);
    } catch (e) {
      setError(`Couldn’t create the key. ${e instanceof Error ? e.message : ""}`);
    } finally {
      setBusy(false);
    }
  }

  if (secret)
    return (
      <div role="status" className="w-full space-y-2 rounded-lg border border-signal/40 bg-signal/5 p-3">
        <p>Copy this key now. It won’t appear again.</p>
        <code className="ph-no-capture block select-all break-all rounded-md bg-ink-900 p-2 text-xs">{secret}</code>
        <div className="flex items-center justify-end gap-3">
          <CopyId value={secret} label="ingest key" text="Copy key" />
          <button type="button" className="btn-ghost" onClick={() => setSecret("")}>Done</button>
        </div>
      </div>
    );
  if (!open)
    return (
      <button type="button" className="btn-ghost" onClick={() => setOpen(true)}>
        <IconPlus className="size-4" aria-hidden /> {label}
      </button>
    );
  return (
    <form onSubmit={create} className="w-full space-y-2">
      <label className="block font-medium">
        Key name
        <input autoFocus required maxLength={100} className="input mt-1.5" value={name}
          placeholder="Production checkout agent" onChange={(e) => setName(e.target.value)} />
      </label>
      {error && <p role="alert" className="text-fail">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-ghost" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>Cancel</button>
        <button className="btn-primary" disabled={busy || !name.trim()}>{busy ? "Creating…" : "Create key"}</button>
      </div>
    </form>
  );
}

const day = (s: string) => new Date(s).toLocaleDateString();

export function IngestKeys({ canManage, dev = false }: { canManage: boolean; dev?: boolean }) {
  const [keys, setKeys] = useState<Key[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [revoking, setRevoking] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const abort = new AbortController();
    setError("");
    send(path, { cache: "no-store", signal: abort.signal })
      .then(setKeys)
      .catch((e) => {
        if (!abort.signal.aborted) setError(`Couldn’t load ingest keys. ${e.message}`);
      });
    return () => abort.abort();
  }, [attempt]);

  async function revoke(id: string) {
    setBusy(true);
    setError("");
    try {
      await send(`${path}/${encodeURIComponent(id)}`, { method: "DELETE" });
      setKeys((prev) => prev && prev.filter((k) => k.id !== id));
      setRevoking("");
    } catch (e) {
      setError(`Couldn’t revoke the key. ${e instanceof Error ? e.message : ""}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card overflow-hidden text-[13px]">
      <h2 className="hairline px-4 py-3 font-semibold text-fg">Ingest keys</h2>
      <div className="space-y-4 p-4">
        <p className="text-fg-muted">
          {dev
            ? "Dev mode uses the key in TRACELY_KEY. Creating and revoking keys needs sign-in."
            : canManage
              ? "Your agents send traces with these. Create one per service, so you can revoke one without stopping the others."
              : "Your agents send traces with these. An owner or admin can create and revoke them."}
        </p>
        {canManage && !dev && <NewIngestKey onCreated={(k) => setKeys((prev) => [k, ...(prev ?? [])])} />}
        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 text-fail">
            {error}
            {!keys && <button className="btn-ghost" onClick={() => setAttempt((a) => a + 1)}>Retry</button>}
          </div>
        )}
        {!keys && !error && <p role="status" className="text-fg-muted">Loading keys…</p>}
        {keys?.length === 0 && <p className="text-fg-muted">No ingest keys yet.</p>}
        {keys?.map((k) => (
          <div key={k.id} className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3">
            <div className="min-w-0">
              <p className="break-all font-medium">{k.name || "Unnamed key"}</p>
              <p className="mt-1 text-xs text-fg-muted">
                <code>{k.prefix}…</code> · Created {day(k.created_at)} ·{" "}
                {k.last_used_at ? `Last used ${new Date(k.last_used_at).toLocaleString()}` : "Not used yet"}
              </p>
            </div>
            {canManage && !dev && (revoking === k.id ? (
              <div className="flex flex-wrap items-center gap-2">
                Anything using it stops working.
                <button className="btn-ghost" disabled={busy} onClick={() => setRevoking("")}>Cancel</button>
                <button className="btn-danger" disabled={busy} onClick={() => void revoke(k.id)}>Confirm revoke</button>
              </div>
            ) : (
              <button className="btn-ghost" aria-label={`Revoke ${k.name || k.prefix}`} disabled={busy} onClick={() => setRevoking(k.id)}>Revoke</button>
            ))}
          </div>
        ))}
      </div>
    </section>
  );
}
