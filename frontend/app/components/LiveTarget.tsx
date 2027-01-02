"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

type Target = { agent: string; configured: boolean; host: string; max_requests: number; max_turns: number; min_turns: number };

/** What a person reads and confirms before an audit messages a live agent. The server refuses a
 *  live run without the confirmation, whoever asks. */
export function LiveTarget({ auditId, conversations, confirmed, onConfirm }: {
  auditId: string; conversations: number; confirmed: boolean; onConfirm: (ok: boolean) => void;
}) {
  const [target, setTarget] = useState<Target | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    fetch(`/api/audits/${auditId}/live-target`, { signal: abort.signal, cache: "no-store" })
      .then(async (r) => (r.ok ? setTarget(await r.json()) : setError(true)))
      .catch(() => { if (!abort.signal.aborted) setError(true); });
    return () => abort.abort();
  }, [auditId]);

  if (error) return <p role="alert" className="text-[13px] text-fail sm:col-span-2">Could not read the live agent’s endpoint. Reload before running.</p>;
  if (!target) return <p role="status" className="text-[13px] text-fg-muted sm:col-span-2">Checking the live agent…</p>;
  if (!target.configured) return (
    <p role="alert" className="text-[13px] text-warn sm:col-span-2">
      {target.agent || "This audit’s agent"} has no endpoint.{" "}
      <Link className="text-signal hover:underline" href="/scenarios">Add it under Scenarios</Link> before running.
    </p>
  );
  const each = conversations ? Math.min(target.max_turns, Math.floor(target.max_requests / conversations)) : 0;
  const fits = conversations > 0 && each >= target.min_turns;
  return (
    <div className="space-y-2 rounded-lg border border-warn/40 bg-warn/5 p-3 text-[13px] sm:col-span-2">
      <p>
        <strong>This run messages a live agent.</strong> It sends real requests to {target.agent} at{" "}
        <span className="font-mono">{target.host}</span>, and the agent may take real actions: send, buy, change or delete.
        Use a staging copy with test data.
      </p>
      {conversations > 0 && (fits
        ? <p className="text-fg-muted">At most {conversations * each} requests: {conversations} conversation{conversations === 1 ? "" : "s"} × {each} message{each === 1 ? "" : "s"}. Failed requests are not sent again.</p>
        : <p role="alert" className="text-fail">{conversations} conversations of at least {target.min_turns} messages do not fit the cap of {target.max_requests} requests. Run fewer, or raise the cap in Settings.</p>)}
      <p className="text-fg-muted">Trace this agent with Tracely and continue the request’s trace. Otherwise its tool calls stay unseen, and conversations that turn on them are left Ungraded.</p>
      <label className="flex items-start gap-2">
        <input type="checkbox" className="mt-0.5" checked={confirmed && fits} disabled={!fits} onChange={(e) => onConfirm(e.target.checked)} />
        I may test this agent, and I accept that its actions are real.
      </label>
    </div>
  );
}
