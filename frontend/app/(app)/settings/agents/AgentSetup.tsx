"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { IconCheck, IconCopy } from "@/app/components/icons";
import { WatchLink } from "@/app/components/WatchLink";
import { GITHUB_URL } from "@/app/lib/site";

const workflows = [
  "triage", "regression", "release", "incidents", "costs", "operations",
  "audits", "coverage", "experiments", "grading", "scenarios", "simulations",
];
const clients = ["Codex", "Claude Code", "Cursor / JSON"] as const;
type Client = typeof clients[number];

export function mcpUrl(input: string) {
  try {
    const url = new URL(input);
    if (url.username || url.password || url.search || url.hash) return "";
    if (url.protocol !== "https:" && !(url.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname))) return "";
    return url.href.replace(/\/+$/, "").replace(/\/mcp$/, "") + "/mcp";
  } catch {
    return "";
  }
}

export function configuration(client: Client, url: string, key = "YOUR_TRACELY_KEY") {
  const quoted = "'" + url.replaceAll("'", "'\\''") + "'";
  if (client === "Codex") return `codex mcp add tracely --url ${quoted} --bearer-token-env-var TRACELY_KEY`;
  if (client === "Claude Code") return `claude mcp add --transport http tracely ${quoted} --header "Authorization: Bearer \${TRACELY_KEY:?Set TRACELY_KEY first}"`;
  return JSON.stringify({ mcpServers: { tracely: { url, headers: { Authorization: `Bearer ${key}` } } } }, null, 2);
}

function Copy({ value, label }: { value: string; label: string }) {
  const [status, setStatus] = useState("");
  return <button type="button" className="btn-ghost min-h-11 shrink-0" onClick={async () => {
    try {
      await navigator.clipboard.writeText(value);
      setStatus("Copied");
    } catch {
      setStatus("Clipboard blocked");
    }
    setTimeout(() => setStatus(""), 2000);
  }}>
    {status === "Copied" ? <IconCheck className="h-4 w-4 text-ok" /> : <IconCopy className="h-4 w-4" />}
    <span aria-live="polite">{status || label}</span>
  </button>;
}

function Snippet({ value, label = "Copy command" }: { value: string; label?: string }) {
  return <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-ink p-3">
    <pre className="min-w-0 flex-1 basis-64 whitespace-pre-wrap break-all font-mono text-xs leading-5 text-fg">{value}</pre>
    <Copy value={value} label={label} />
  </div>;
}

export function AgentSetup({ dev, devKey, workspace, api }: {
  dev: boolean; devKey?: string; workspace?: string; api: string;
}) {
  const [skill, setSkill] = useState("all");
  const [client, setClient] = useState<Client>("Codex");
  const [host, setHost] = useState(api);
  const [secret, setSecret] = useState(devKey || "");
  const [showKey, setShowKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [downloadError, setDownloadError] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [scopes, setScopes] = useState(["read"]);
  const json = client === "Cursor / JSON";
  const url = mcpUrl(host);
  const selected = skill === "all" ? workflows : [skill];
  const setup = 'printf "Tracely key: " && read -rs TRACELY_KEY && export TRACELY_KEY && echo && ';
  useEffect(() => {
    if (!api) {
      const name = window.location.hostname;
      if (name === "tracely-ai.com" || name === "app.tracely-ai.com") setHost("https://api.tracely-ai.com");
      else if (["localhost", "127.0.0.1", "[::1]"].includes(name)) setHost(`http://${name}:8000`);
    }
  }, [api]);

  async function createKey() {
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/experiment-keys", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "Tracely MCP", scopes, days: 30 }),
      });
      const data = await res.json();
      if (!res.ok || !data.key) throw new Error();
      setSecret(data.key);
    } catch {
      setError("Couldn’t confirm key creation. Check API keys before trying again.");
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    setDownloading(true);
    setDownloadError(false);
    try {
      const res = await fetch("/api/agent/skills");
      if (!res.ok || !res.headers.get("content-type")?.includes("application/zip")) throw new Error();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await res.blob());
      link.download = "tracely-skills.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch {
      setDownloadError(true);
    } finally {
      setDownloading(false);
    }
  }

  return <div className="mx-auto max-w-3xl space-y-5 text-sm leading-relaxed text-fg-muted">
    <header>
      <Link href="/assistant" className="inline-flex min-h-11 items-center text-signal hover:underline">← Assistant</Link>
      <h1 className="font-display text-3xl font-bold tracking-tight text-fg">Connect your coding assistant</h1>
      <p className="mt-2">Use MCP to work with {workspace || "this workspace"} from your editor. Tracely’s built-in assistant works without this setup.</p>
      <a href="#skills" className="inline-flex min-h-11 items-center text-signal hover:underline">Already connected? Get the skills ↓</a>
    </header>
    <section className="card space-y-4 p-4 sm:p-6">
      <h2 className="text-base font-semibold text-fg">1. Choose your client</h2>
      <div className="flex flex-wrap gap-2">
        {clients.map(name => <button key={name} aria-pressed={client === name} onClick={() => setClient(name)}
          className="btn-ghost min-h-11 aria-pressed:border-signal/50 aria-pressed:bg-signal/10 aria-pressed:text-signal">{name}</button>)}
      </div>
      <label className="block">Tracely API address
        <input className="input mt-1 min-h-11 font-mono" type="url" value={host} onChange={e => setHost(e.target.value)} placeholder="https://api.example.com" />
      </label>
      {url ? <div className="flex flex-wrap items-center justify-between gap-2"><code className="min-w-0 break-all text-xs">{url}</code><Copy label="Copy MCP URL" value={url} /></div> :
        <p role="alert">Enter a trusted HTTPS API address or a local development server.</p>}
      <div className="space-y-3 border-t border-line pt-5">
        <div className="flex flex-wrap items-center gap-3"><h2 className="text-base font-semibold text-fg">2. Give your client access</h2><WatchLink /></div>
        {dev ? <p>Local development uses your workspace ingest key. It can start runs and write data.</p> :
          <><p>Create a personal key for 30 days. Read access is included. Grant additional permissions only if needed.</p>
            <div className="flex flex-wrap gap-x-5">
              {[["run","Start paid runs"],["publish","Publish results"],["manage","Edit and delete"]].map(([scope,label]) =>
                <label key={scope} className="flex min-h-11 items-center gap-2"><input type="checkbox" disabled={busy || !!secret}
                  checked={scopes.includes(scope)} onChange={e => setScopes(e.target.checked ? [...scopes, scope] : scopes.filter(s => s !== scope))} />{label}</label>)}
            </div>
            {!secret && <button disabled={busy} onClick={createKey} className="btn-primary min-h-11">{busy ? "Creating…" : scopes.length === 1 ? "Create read-only key" : "Create access key"}</button>}
          </>}
        {dev && !secret && <p role="alert">No ingest key is available. Check the workspace connection or use your existing key.</p>}
        {error && <p role="alert" className="text-fail">{error}</p>}
        {secret && <div className="flex flex-wrap items-center gap-3">
          <Copy label="Copy key" value={secret} />
          <button type="button" className="btn-ghost min-h-11" aria-pressed={showKey} onClick={() => setShowKey(!showKey)}>
            {showKey ? "Hide key" : "Show key"}
          </button>
          {showKey && <input className="input ph-no-capture min-h-11 font-mono" aria-label="Private key" readOnly value={secret} onFocus={e => e.target.select()} />}
          <span>{dev ? "Keep this key private." : "Save this key now. You won’t see it again."}</span>
        </div>}
        <Link href="/settings/api-keys" className="inline-block text-signal hover:underline">Manage API keys →</Link>
      </div>
      <div className="space-y-3 border-t border-line pt-5">
        <h2 className="text-base font-semibold text-fg">3. Add Tracely to {json ? "your client" : client}</h2>
        {json ? <p>Merge this entry into your private MCP settings. In Cursor, use ~/.cursor/mcp.json. Replace the placeholder with your key. Keep the file out of source control.</p> :
          <p>Run this command in bash or zsh. When prompted, copy your key above, paste it and press Enter. The key stays hidden as you type.</p>}
        {url && <Snippet key={client + url} label={json ? "Copy template" : "Copy setup command"} value={(json ? "" : setup) + configuration(client, url)} />}
        {client === "Codex" && <p>Start Codex in that terminal. For future sessions, set TRACELY_KEY before starting Codex.</p>}
        {client === "Claude Code" && <p>Claude Code stores the resolved header locally. Keep your configuration private.</p>}
        {json && secret && url && <Copy label="Copy private config with key" value={configuration(client, url, secret)} />}
        <p>Restart the client and keep approval enabled for writes. Check the connection with this request.</p>
        <Snippet label="Copy request" value="Use Tracely to list my five latest traces. Don’t change anything." />
      </div>
    </section>
    <section id="skills" className="card scroll-mt-20 space-y-3 p-4 sm:p-6">
      <h2 className="text-base font-semibold text-fg">Add skills <span className="font-normal text-fg-faint">· Optional</span></h2>
      <p>MCP already includes 12 prompts. Try <code>tracely-triage</code> to investigate failures or <code>tracely-release</code> to check a release. For automatic skill selection, run this in your project.</p>
      <label className="block">Install
        <select className="input mt-1 min-h-11" value={skill} onChange={e => setSkill(e.target.value)}>
          <option value="all">All 12 workflow skills</option>
          {workflows.map(name => <option value={name} key={name}>tracely-{name}</option>)}
        </select>
      </label>
      <Snippet key={skill} value={`npx skills add ${GITHUB_URL} --skill ${selected.map(name => "tracely-" + name).join(" ")}`} />
      <button className="btn-ghost min-h-11" disabled={downloading} onClick={download}>{downloading ? "Preparing…" : "Download 12 skills (.zip)"}</button>
      {downloadError && <p role="alert" className="text-fail">Download unavailable. Use the install command above or update the backend.</p>}
      <p className="text-xs">For local installation, extract the archive and run <code>npx skills add ./skills</code> from the extracted folder.</p>
    </section>
  </div>;
}
