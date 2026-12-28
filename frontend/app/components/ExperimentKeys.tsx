"use client";
import { useEffect, useState } from "react";
import { CopyId } from "./CopyId";
import { IconCheck, IconPlus } from "./icons";

type Key = { id: string; name: string; scopes: string[]; expires: number };
const choices = [
  ["read", "Read", "View results, traces and workspace settings."],
  ["publish", "Publish", "Save datasets, stream results and stop Python runs."],
  ["run", "Run", "Start and control runs, gates and comparisons."],
  ["manage", "Manage", "Edit or delete resources, schedule runs and approve changes."],
];
const path = "/api/experiment-keys";

function loadMessage(status: number) {
  if (status === 401) return "Sign in again to view your experiment keys.";
  if (status === 403) return "You don’t have access to experiment keys in this workspace.";
  if (status === 404) return "Experiment keys are unavailable. Check that the API server is up to date.";
  return "Couldn’t load experiment keys. Check your connection and try again.";
}

export function ExperimentKeys({ dev = false }: { dev?: boolean }) {
  const [keys, setKeys] = useState<Key[] | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState(["read"]);
  const [revoking, setRevoking] = useState("");
  useEffect(() => {
    if (dev) return;
    const abort = new AbortController();
    fetch(path, { cache: "no-store", signal: abort.signal })
      .then(async (r) => {
        const data = r.ok ? await r.json() : null;
        if (abort.signal.aborted) return;
        if (!Array.isArray(data)) setError(loadMessage(r.status));
        else setKeys(data);
      })
      .catch(() => {
        if (!abort.signal.aborted) setError(loadMessage(0));
      });
    return () => abort.abort();
  }, [attempt, dev]);

  async function update(id: string, form?: FormData) {
    setBusy(true);
    setError("");
    try {
      const r = await fetch(path + (id ? "/" + encodeURIComponent(id) : ""), {
        method: id ? "DELETE" : "POST",
        headers: { "Content-Type": "application/json" },
        body: form
          ? JSON.stringify({ name: name.trim(), days: Number(form.get("days")), scopes })
          : undefined,
      });
      const data = await r.json();
      if (!r.ok) {
        setError(typeof data.detail === "string" ? data.detail : "Check your key settings and try again.");
        return;
      }
      if (id) {
        setKeys((prev) => prev && prev.filter((k) => k.id !== id));
        setRevoking("");
      } else {
        const { key, ...item } = data;
        setSecret(key);
        setKeys((prev) => [item, ...(prev ?? [])]);
        setOpen(false);
      }
    } catch {
      setError("Couldn’t confirm this change. Refresh the page to check your keys.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card overflow-hidden text-[13px]">
      <div className="hairline flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <h2 className="font-semibold text-fg">Python experiment keys</h2>
        {keys && !open && !secret && (
          <button
            className="btn-ghost"
            disabled={!!revoking}
            onClick={() => {
              setError("");
              setName("");
              setScopes(["read"]);
              setOpen(true);
            }}
          >
            <IconPlus className="size-4" aria-hidden />
            New key
          </button>
        )}
      </div>
      <div className="space-y-4 p-4">
        <p className="text-fg-muted">
          {dev ? "In dev mode, set " : "Set "}
          <code className="rounded border border-line bg-ink-900 px-1.5 py-0.5 text-xs text-fg">
            TRACELY_KEY
          </code>
          {dev
            ? " in Python to your local dev key. Personal keys require sign-in."
            : " in Python to a personal key for this workspace. Use a separate ingest key for traces."}
        </p>
        {!dev && !keys && !error && (
          <p role="status" className="text-fg-muted">
            Loading keys…
          </p>
        )}
        {error && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/30 bg-warn/5 px-3 py-2 text-warn"
          >
            {error}
            {!keys && (
              <button
                className="btn-ghost"
                onClick={() => {
                  setError("");
                  setAttempt((a) => a + 1);
                }}
              >
                Retry
              </button>
            )}
          </div>
        )}
        {open && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void update("", new FormData(e.currentTarget));
            }}
          >
            <fieldset disabled={busy} className="min-w-0 space-y-4">
              <div className="grid gap-3 sm:grid-cols-[1fr_10rem]">
                <label className="font-medium">
                  Key name
                  <input
                    autoFocus
                    className="input mt-1.5"
                    placeholder="Notebook or CI job"
                    required
                    maxLength={100}
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                </label>
                <label className="font-medium">
                  Expires in
                  <select name="days" defaultValue="30" className="input mt-1.5">
                    {[1, 7, 30, 90].map((d) => (
                      <option key={d} value={d}>
                        {d} {d === 1 ? "day" : "days"}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <fieldset className="min-w-0">
                <legend className="font-medium">Permissions</legend>
                <p className="mb-2 mt-1 text-xs text-fg-muted">
                  Select Read and Publish to run experiments in Python and watch results live.
                </p>
                <div className="grid gap-2 md:grid-cols-2">
                  {choices.map(([id, title, description]) => {
                    const checked = scopes.includes(id);
                    return (
                      <label
                        key={id}
                        className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors focus-within:ring-2 focus-within:ring-signal/60 ${
                          checked ? "border-signal/50 bg-signal/5" : "border-line hover:border-signal/40"
                        }`}
                      >
                        <input
                          className="sr-only"
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setScopes(checked ? scopes.filter((s) => s !== id) : [...scopes, id])
                          }
                        />
                        <span
                          aria-hidden
                          className={`mt-0.5 grid size-4 shrink-0 place-items-center rounded border ${
                            checked ? "border-signal bg-signal text-ink-900" : "border-fg-faint"
                          }`}
                        >
                          {checked && <IconCheck className="size-3.5" strokeWidth={3} />}
                        </span>
                        <span>
                          <span className="flex flex-wrap items-center gap-x-2 font-medium">
                            {title}
                            {(id === "run" || id === "manage") && (
                              <span className="text-[11px] font-normal text-warn">May incur costs</span>
                            )}
                          </span>
                          <span className="mt-1 block text-xs leading-relaxed text-fg-muted">
                            {description}
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>
              <div className="flex items-center justify-end gap-2">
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
                <button className="btn-primary" disabled={busy || !name.trim() || !scopes.length}>
                  {busy ? "Creating…" : "Create key"}
                </button>
              </div>
            </fieldset>
          </form>
        )}
        {secret && (
          <div role="status" className="space-y-2 rounded-lg border border-signal/40 bg-signal/5 p-3">
            <p>Copy this key now. It won’t appear again.</p>
            <code className="block select-all break-all rounded-md bg-ink-900 p-2 text-xs">{secret}</code>
            <div className="flex items-center justify-end gap-3">
              <CopyId value={secret} label="key" text="Copy key" />
              <button className="btn-ghost" onClick={() => setSecret("")}>
                Done
              </button>
            </div>
          </div>
        )}
        {keys?.map((k) => (
          <div
            key={k.id}
            className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3"
          >
            <div className="min-w-0">
              <p className="break-all font-medium">{k.name}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-fg-muted">
                {k.scopes.map((s) => (
                  <span key={s} className="rounded border border-line px-1.5 capitalize">
                    {s}
                  </span>
                ))}
                {k.expires * 1000 > Date.now() ? "Expires" : "Expired"}{" "}
                {new Date(k.expires * 1000).toLocaleDateString()}
              </div>
            </div>
            {revoking === k.id ? (
              <div className="flex flex-wrap items-center gap-2">
                Revoke immediately?
                <button
                  className="btn-ghost"
                  disabled={busy}
                  onClick={() => {
                    setRevoking("");
                    setError("");
                  }}
                >
                  Cancel
                </button>
                <button className="btn-danger" disabled={busy} onClick={() => void update(k.id)}>
                  Confirm revoke
                </button>
              </div>
            ) : (
              <button
                className="btn-ghost"
                disabled={open || !!secret || !!revoking}
                onClick={() => setRevoking(k.id)}
              >
                Revoke
              </button>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
