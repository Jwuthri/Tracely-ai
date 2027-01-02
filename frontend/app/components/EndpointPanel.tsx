"use client";

import { useEffect, useState } from "react";
import type { AgentEndpoint, ApprovedHost } from "@/app/lib/api";
import { Badge, FIELD, LABEL } from "./ui";


/** Where Tracely calls this agent. The token is write-only: it is Fernet-encrypted server-side and
 *  the GET only ever reports `has_token`, so an existing token is never rendered back into the
 *  browser — leaving the field blank on an update keeps the stored one. */
export function EndpointPanel({
  agentSlug,
  onConfigured,
}: {
  agentSlug: string;
  onConfigured: (configured: boolean) => void;
}) {
  const [ep, setEp] = useState<AgentEndpoint | null>(null);
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [replyPath, setReplyPath] = useState("");
  // Set when the ENDPOINT mints the session id and expects it echoed (see the label).
  const [sessionPath, setSessionPath] = useState("");
  // The body key the session id travels under. Paired with sessionPath: capturing the id
  // and sending it back under the wrong key looks exactly like no session at all.
  const [sessionKey, setSessionKey] = useState("conversation_id");
  const [extraBody, setExtraBody] = useState("");
  const [hosts, setHosts] = useState<ApprovedHost[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let live = true;
    setEp(null);
    setErr(null);
    setSaved(false);
    fetch(`/api/agents/${encodeURIComponent(agentSlug)}/endpoint`)
      .then((r) => r.json())
      .then((d: AgentEndpoint) => {
        if (!live) return;
        setEp(d);
        setUrl(d.url ?? "");
        setReplyPath(d.reply_path ?? "");
        setSessionPath(d.session_path ?? "");
        // A configured endpoint's session key is taken verbatim — "" is a deliberate choice
        // (no session field at all), and re-arming the default here made it unpersistable.
        setSessionKey(d.configured ? (d.session_key ?? "") : "conversation_id");
        setExtraBody(
          d.extra_body && Object.keys(d.extra_body).length
            ? JSON.stringify(d.extra_body, null, 2)
            : "",
        );
        setHosts(d.approved_hosts ?? []);
        setToken("");
        setOpen(!d.configured); // nothing set up yet → open the form straight away
        onConfigured(Boolean(d.configured));
      })
      .catch(() => live && setErr("Could not load the endpoint config."));
    return () => {
      live = false;
    };
  }, [agentSlug, onConfigured]);

  async function save() {
    // Parse before any network call: a typo in the JSON should be an inline message, not a
    // 400 round-trip, and definitely not a body that breaks every future conversation.
    let parsedBody: unknown = {};
    if (extraBody.trim()) {
      try {
        parsedBody = JSON.parse(extraBody);
      } catch {
        setErr("Extra body fields must be valid JSON.");
        return;
      }
      if (parsedBody === null || typeof parsedBody !== "object" || Array.isArray(parsedBody)) {
        setErr("Extra body fields must be a JSON object, e.g. {\"tenant_id\": \"acme\"}.");
        return;
      }
    }
    setBusy(true);
    setErr(null);
    setSaved(false);
    try {
      const r = await fetch(`/api/agents/${encodeURIComponent(agentSlug)}/endpoint`, {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          url,
          token: token || undefined,
          reply_path: replyPath,
          session_path: sessionPath,
          session_key: sessionKey,
          extra_body: parsedBody,
          approved_hosts: hosts.filter((h) => h.host.trim()),
        }),
      });
      const d = await r.json().catch(() => null);
      if (!r.ok) {
        setErr(d?.detail ?? `Could not save (HTTP ${r.status})`);
        return;
      }
      setEp({ ...(ep ?? { agent_id: "" }), configured: true, url, has_token: d?.has_token });
      setToken("");
      setSaved(true);
      setOpen(false);
      onConfigured(true);
    } catch {
      setErr("Could not save: the server is unreachable.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
        <div className="flex items-center gap-2.5">
          <span className="text-[13px] font-semibold text-fg">Agent endpoint</span>
          {ep &&
            (ep.configured ? (
              <Badge variant="ok" dot>
                configured
              </Badge>
            ) : (
              <Badge variant="warn" dot>
                not set
              </Badge>
            ))}
          {saved && <span className="font-mono text-[11px] text-ok">saved</span>}
        </div>
        <button onClick={() => setOpen((o) => !o)} className="btn-ghost text-[12.5px]">
          {open ? "Cancel" : ep?.configured ? "Edit" : "Set up"}
        </button>
      </div>

      {!open && ep?.configured && (
        <div className="grid gap-3 px-4 py-3 sm:grid-cols-[1fr_auto]">
          <div className="min-w-0">
            <div className={LABEL}>URL</div>
            <div className="mt-1 truncate font-mono text-[12.5px] text-fg">{ep.url}</div>
          </div>
          <div>
            <div className={LABEL}>Auth</div>
            <div className="mt-1 font-mono text-[12.5px] text-fg-muted">
              {ep.has_token ? "bearer token stored" : "none"}
            </div>
          </div>
        </div>
      )}

      {!open && ep && !ep.configured && (
        <p className="px-4 py-4 text-[12.5px] text-fg-faint">
          Scenarios can&apos;t run until Tracely knows where to reach this agent.
        </p>
      )}

      {open && (
        <div className="space-y-3 px-4 py-4">
          <div>
            <label className={LABEL} htmlFor="ep-url">
              URL
            </label>
            <input
              id="ep-url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://staging.example.com/agent/chat"
              className={`${FIELD} mt-1`}
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className={LABEL} htmlFor="ep-token">
                Bearer token {ep?.has_token && <span className="text-fg-faint">(stored)</span>}
              </label>
              <input
                id="ep-token"
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder={ep?.has_token ? "leave blank to keep" : "optional"}
                className={`${FIELD} mt-1`}
              />
            </div>
            <div>
              <label className={LABEL} htmlFor="ep-reply">
                Reply path <span className="text-fg-faint">(optional)</span>
              </label>
              <input
                id="ep-reply"
                value={replyPath}
                onChange={(e) => setReplyPath(e.target.value)}
                placeholder="auto-detects OpenAI / reply / output"
                className={`${FIELD} mt-1`}
              />
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className={LABEL} htmlFor="ep-session-key">
                Session key
              </label>
              <input
                id="ep-session-key"
                value={sessionKey}
                onChange={(e) => setSessionKey(e.target.value)}
                placeholder="conversation_id"
                className={`${FIELD} mt-1`}
              />
            </div>
            <div>
              <label className={LABEL} htmlFor="ep-session">
                Session path <span className="text-fg-faint">(optional)</span>
              </label>
              <input
                id="ep-session"
                value={sessionPath}
                onChange={(e) => setSessionPath(e.target.value)}
                placeholder="session_id — only if your API mints the session"
                className={`${FIELD} mt-1`}
              />
            </div>
          </div>
          <p className="-mt-2 text-[11.5px] text-fg-faint">
            <b>Key</b> is the body field the session id travels in. Leave <b>path</b> blank if your
            API accepts an id we supply. Set it when the API returns its own — turn 1 then sends no
            session, and every later turn echoes back whatever came out of that path. The two must
            agree: capturing <code>session_id</code> and sending it as{" "}
            <code>conversation_id</code> looks exactly like no session at all, and every turn opens
            a new conversation.
          </p>
          <div>
            <label className={LABEL} htmlFor="ep-body">
              Extra body fields <span className="text-fg-faint">(optional JSON)</span>
            </label>
            <textarea
              id="ep-body"
              value={extraBody}
              onChange={(e) => setExtraBody(e.target.value)}
              rows={3}
              placeholder={'{"tenant_id": "acme", "locale": "en"}'}
              className={`${FIELD} mt-1 resize-y leading-relaxed`}
            />
            <p className="mt-1 text-[12px] text-fg-faint">
              Merged into every request. Query params don&apos;t need this — put them in the URL.
            </p>
          </div>
          <fieldset>
            <legend className={LABEL}>
              Preview hosts <span className="text-fg-faint">(optional)</span>
            </legend>
            <p className="mt-1 text-[12px] leading-relaxed text-fg-faint">
              Hosts CI may test instead of the URL above, with{" "}
              <code className="text-fg-muted">tracely simulate --endpoint-url</code>. Use * in the
              first part, such as <code className="text-fg-muted">pr-*.preview.example.com</code>.
              Send the token only to hosts you control: anyone with your CI key can choose which
              matching host receives it.
            </p>
            {hosts.map((h, i) => {
              const update = (patch: Partial<ApprovedHost>) =>
                setHosts(hosts.map((other, j) => (j === i ? { ...other, ...patch } : other)));
              return (
                <div key={i} className="mt-2 flex flex-wrap items-center gap-3">
                  <input
                    aria-label={`Preview host ${i + 1}`}
                    value={h.host}
                    onChange={(e) => update({ host: e.target.value })}
                    placeholder="pr-*.preview.example.com"
                    className={`${FIELD} min-w-0 flex-1 basis-60`}
                  />
                  <label className="flex items-center gap-1.5 text-[12px] text-fg-muted">
                    <input
                      type="checkbox"
                      checked={h.credentials}
                      onChange={(e) => update({ credentials: e.target.checked })}
                    />
                    Send token and headers
                  </label>
                  <button
                    type="button"
                    aria-label={`Remove preview host ${i + 1}`}
                    onClick={() => setHosts(hosts.filter((_, j) => j !== i))}
                    className="btn-ghost text-[12px]"
                  >
                    Remove
                  </button>
                </div>
              );
            })}
            <button
              type="button"
              onClick={() => setHosts([...hosts, { host: "", credentials: false }])}
              className="btn-ghost mt-2 text-[12px]"
            >
              Add host
            </button>
          </fieldset>
          <p className="text-[12px] leading-relaxed text-fg-faint">
            Tracely POSTs <code className="text-fg-muted">{`{messages, conversation_id}`}</code> and
            sends a <code className="text-fg-muted">traceparent</code> header. If your service is
            OTel-instrumented it continues that trace, so its tool calls nest inside the graded
            conversation.
          </p>
          <div className="flex items-center gap-3">
            <button onClick={save} disabled={busy || !url.trim()} className="btn-primary">
              {busy ? "Saving…" : "Save endpoint"}
            </button>
            {err && (
              <p role="alert" className="text-[12px] text-fail">
                {err}
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
