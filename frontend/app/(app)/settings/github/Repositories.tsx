"use client";

import { useState, type FormEvent } from "react";

type Repository = {
  agent_id: string;
  agent: string;
  host: string;
  repo: string;
  path: string;
  token_expires: string;
};
export type Connections = { repositories: Repository[]; agents: { id: string; slug: string }[] };

const label = "block space-y-1.5 text-[13px] font-medium text-fg";
const hint = "text-[12.5px] leading-relaxed text-fg-muted";

export function Repositories({ initial, canManage }: { initial: Connections; canManage: boolean }) {
  const [rows, setRows] = useState(initial.repositories);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  async function send(path: string, init: RequestInit) {
    setBusy(true);
    setError("");
    setDone("");
    try {
      const r = await fetch(path, init);
      const data = await r.json();
      if (!r.ok) throw Error(typeof data.detail === "string" ? data.detail : "Check the form and try again.");
      const list = await fetch("/api/github-repositories", { cache: "no-store" });
      if (list.ok) setRows((await list.json()).repositories);
      return data;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not reach the server.");
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function connect(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = await send("/api/github-repositories", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(Object.fromEntries(new FormData(form))),
    });
    if (!data) return;
    form.reset();
    setDone(`Connected ${data.repo} to ${data.agent}. Tracely can read ${data.readable} files on ${data.branch}.`);
  }

  return (
    <>
      <section className="card overflow-hidden">
        <h2 className="hairline px-4 py-3 text-[13px] font-semibold text-fg">Connected repositories</h2>
        {!rows.length && <p className="px-4 py-8 text-center text-[13px] text-fg-muted">No repository connected yet.</p>}
        {rows.map((r) => (
          <div key={r.agent_id} className="flex flex-wrap items-center justify-between gap-3 border-b border-line/50 px-4 py-3 text-[13px] last:border-0">
            <div className="min-w-0">
              <div className="break-all font-medium text-fg">
                {r.agent} → {r.repo}
                {r.path && `/${r.path}`}
              </div>
              <div className="text-fg-muted">
                {new URL(r.host).host}
                {r.token_expires && ` · Token expires ${r.token_expires.slice(0, 10)}`}
              </div>
            </div>
            {canManage && (
              <button
                className="btn-ghost"
                disabled={busy}
                aria-label={`Disconnect ${r.agent}`}
                onClick={() =>
                  confirm(`Disconnect ${r.repo} from ${r.agent}? Open pull requests stay on GitHub.`) &&
                  send(`/api/github-repositories/${encodeURIComponent(r.agent_id)}`, { method: "DELETE" })
                }
              >
                Disconnect
              </button>
            )}
          </div>
        ))}
      </section>

      {error && <p role="alert" className="text-[13px] text-fail">{error}</p>}
      {done && <p role="status" className="text-[13px] text-ok">{done}</p>}

      {!canManage ? (
        <p className={hint}>An owner or admin of this workspace can connect a repository.</p>
      ) : !initial.agents.length ? (
        <p className={hint}>Send a trace first. Agents appear here once Tracely has seen them.</p>
      ) : (
        <form onSubmit={connect} className="card space-y-5 p-5">
          <h2 className="text-[13px] font-semibold text-fg">Connect or replace a repository</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className={label}>
              Agent
              <select name="agent_id" required className="input w-full">
                {initial.agents.map((a) => (
                  <option key={a.id} value={a.id}>{a.slug}</option>
                ))}
              </select>
            </label>
            <label className={label}>
              Repository
              <input name="repo" required maxLength={200} placeholder="owner/name" className="input w-full" />
            </label>
            <label className={label}>
              Path (optional)
              <input name="path" maxLength={500} placeholder="agents/support" className="input w-full" />
            </label>
            <label className={label}>
              GitHub Enterprise address (optional)
              <input name="host" maxLength={300} placeholder="https://github.com" className="input w-full" />
            </label>
          </div>
          <label className={label}>
            Fine-grained token
            <input name="token" type="password" required maxLength={500} autoComplete="off" placeholder="github_pat_…" className="input w-full" />
          </label>
          <div className={`${hint} space-y-2`}>
            <p>
              On GitHub, open <strong>Settings → Developer settings → Personal access tokens → Fine-grained tokens</strong>. Choose{" "}
              <strong>Only select repositories</strong>, pick this one, and set <strong>Contents</strong> and{" "}
              <strong>Pull requests</strong> to <strong>Read and write</strong>. Leave everything else off,
              including <strong>Workflows</strong>.
            </p>
            <p>
              The token is encrypted and never shown again. When someone asks for a fix, files under the path are
              sent to your model provider through OpenRouter.
            </p>
          </div>
          <button className="btn-primary" disabled={busy}>{busy ? "Checking with GitHub…" : "Connect repository"}</button>
        </form>
      )}
    </>
  );
}
