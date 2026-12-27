"use client";
import { useEffect, useState } from "react";
import { CopyId } from "./CopyId";

type Key = { id: string; name: string; scopes: string[]; expires: number };
const choices = {
  read: "Read workspace results, traces and settings for experiments",
  publish: "Save datasets, publish results and stop Python runs",
  run: "Start and control paid runs, gates and comparisons",
  manage: "Modify or delete experiment resources, schedule runs and approve changes. May incur costs.",
};
const path = "/api/experiment-keys";
export function ExperimentKeys() {
  const [keys, setKeys] = useState<Key[]>([]);
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    fetch(path, { cache: "no-store", signal: abort.signal })
      .then(async (r) => {
        if (!r.ok) throw Error();
        setKeys(await r.json());
      })
      .catch(() => {
        if (!abort.signal.aborted) setError("Unable to load experiment keys.");
      });
    return () => abort.abort();
  }, []);
  async function update(id: string, form?: FormData) {
    setBusy(true);
    setError("");
    setSecret("");
    try {
      const r = await fetch(path + (id ? "/" + encodeURIComponent(id) : ""), {
        method: id ? "DELETE" : "POST",
        headers: { "Content-Type": "application/json" },
        body: form
          ? JSON.stringify({
              name: form.get("name"),
              days: Number(form.get("days")),
              scopes: form.getAll("scope"),
            })
          : undefined,
      });
      const data = await r.json();
      if (!r.ok) throw Error(typeof data.detail === "string" ? data.detail : "Check your key settings.");
      if (id) setKeys((prev) => prev.filter((k) => k.id !== id));
      else {
        const { key, ...item } = data;
        setSecret(key);
        setKeys((prev) => [item, ...prev]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update key.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card space-y-4 p-5 text-sm">
      <h2 className="font-semibold">Python experiment keys</h2>
      <p className="text-fg-muted">
        Personal to this workspace. Set TRACELY_KEY in your Python environment. Keep ingest keys separate.
      </p>
      {error && (
        <p role="alert" className="text-warn">
          {error}
        </p>
      )}
      {secret && (
        <div role="status" className="space-y-2 rounded-lg border border-signal/40 p-3">
          <p>Copy this key now. It won’t appear again.</p>
          <code className="break-all">{secret}</code> <CopyId value={secret} label="key" text="Copy key" />
          <button className="btn-ghost" onClick={() => setSecret("")}>
            Hide
          </button>
        </div>
      )}
      {keys.map((k) => (
        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3" key={k.id}>
          <div className="min-w-0 flex-1 break-words">
            {k.name}
            <p className="text-xs text-fg-muted">
              {k.scopes.join(", ")} · Expires {new Date(k.expires * 1000).toLocaleDateString()}
            </p>
          </div>
          <button
            className="btn-ghost"
            disabled={busy}
            onClick={() => {
              if (confirm("Revoke this key immediately?")) void update(k.id);
            }}
          >
            Revoke
          </button>
        </div>
      ))}
      <details>
        <summary className="cursor-pointer text-signal">Create experiment key</summary>
        <form
          className="mt-3 space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            void update("", new FormData(e.currentTarget));
          }}
        >
          <div className="flex flex-wrap gap-3">
            <input
              className="rounded-lg border border-line bg-ink-900 p-2"
              name="name"
              aria-label="Key name"
              placeholder="Notebook or CI job"
              required
              maxLength={100}
            />
            <select
              name="days"
              aria-label="Key lifetime"
              defaultValue="30"
              className="rounded-lg border border-line bg-ink-900 p-2"
            >
              {[1, 7, 30, 90].map((d) => (
                <option key={d} value={d}>
                  {d} days
                </option>
              ))}
            </select>
          </div>
          {Object.entries(choices).map(([k, v]) => (
            <label key={k} className="flex gap-2">
              <input type="checkbox" name="scope" value={k} defaultChecked={k === "read"} />
              {v}
            </label>
          ))}
          <button className="btn-primary" disabled={busy}>
            Create key
          </button>
        </form>
      </details>
    </section>
  );
}
