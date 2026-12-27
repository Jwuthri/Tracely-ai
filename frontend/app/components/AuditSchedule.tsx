"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type { Audit } from "@/app/lib/audits";

type Plan = {
  cadence: "weekly" | "daily" | "versions";
  hour: number;
  watch_versions: boolean;
  focus: boolean;
  run_cents: number;
  month_cents: number;
};
export type ScheduleStatus = {
  enabled: boolean;
  can_edit: boolean;
  next: number | null;
  policy: Plan | null;
  notice: string;
  reserved: number;
  last: string | null;
};
const field = "mt-1 block w-full rounded-lg border border-line bg-ink-800 p-2 text-fg";
const dollars = (cents: number) => "$" + (cents / 100).toFixed(2);

export function AuditSchedule({ audit, onSaved }: {
  audit: Pick<Audit, "id" | "agent" | "config">;
  onSaved?: (status: ScheduleStatus) => void;
}) {
  const path = `/api/audits/${encodeURIComponent(audit.id)}/schedule`;
  const [status, setStatus] = useState<ScheduleStatus>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [cadence, setCadence] = useState<Plan["cadence"]>("weekly");
  const [watch, setWatch] = useState(false);
  const cap = Math.min(1000, audit.config.limits.budget_usd);
  const plan = status?.policy;
  useEffect(() => {
    const controller = new AbortController();
    fetch(path, { signal: controller.signal, cache: "no-store" }).then(async r => {
      if (!r.ok) throw new Error();
      const result: ScheduleStatus = await r.json();
      if (controller.signal.aborted) return;
      setStatus(result);
      setCadence(result.policy?.cadence ?? "weekly");
      setWatch(result.policy?.watch_versions ?? false);
    }).catch(() => { if (!controller.signal.aborted) setError("Couldn’t load schedule. Refresh to retry."); });
    return () => controller.abort();
  }, [path]);

  async function save(body?: Plan) {
    setBusy(true);
    setError("");
    try {
      const r = await fetch(path, { method: body ? "PUT" : "DELETE",
        headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
      const result = await r.json();
      if (!r.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Review the schedule limits.");
      setStatus(result);
      onSaved?.(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn’t update the schedule.");
    } finally { setBusy(false); }
  }

  const content = <>
    {error && <p role="alert" className="mt-3 text-fail">{error}</p>}
    {!status && !error && <p role="status">Loading schedule…</p>}
    {status && <div className="mt-4 space-y-3">
      {status.notice && <p role="status">{status.notice} {status.last &&
        <Link className="text-signal" href={`/audits/${audit.id}/runs/${status.last}`}>Latest automatic run ↗</Link>}</p>}
      {plan && <div className="flex flex-wrap items-center justify-between gap-2">
        <p>{dollars(plan.run_cents)} per run · {dollars(status.reserved)} of {dollars(plan.month_cents)} allocated this month</p>
        {status.enabled && status.can_edit && <button className="btn-ghost" disabled={busy} onClick={() => save()}>Pause schedule</button>}
      </div>}
      {!status.can_edit ? <p>Owners and admins can configure automatic audits.</p> :
      <form className="space-y-3" key={JSON.stringify(status)} onSubmit={e => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        void save({cadence, hour: Number(data.get("hour")), watch_versions: !!audit.agent && (watch || cadence === "versions"),
          focus: data.has("focus"), run_cents: Math.round(Number(data.get("budget")) * 100),
          month_cents: Math.round(Number(data.get("month")) * 100)});
      }}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label>Frequency<select className={field} value={cadence} onChange={e => setCadence(e.target.value as Plan["cadence"])}>
            <option value="weekly">Mondays</option><option value="daily">Daily</option>
            {audit.agent && <option value="versions">New versions only</option>}
          </select></label>
          <label>Hour (UTC)<input className={field} name="hour" type="number" required min={0} max={23}
            disabled={cadence === "versions"} defaultValue={plan?.hour ?? 2}/></label>
          <label>Run budget (USD)<input className={field} name="budget" type="number" step=".01" required min=".01" max={cap}
            defaultValue={plan ? plan.run_cents / 100 : Math.min(1,cap)}/></label>
          <label>Monthly allocation (USD)<input className={field} name="month" type="number" step=".01" required min=".01"
            max={10000} defaultValue={plan ? plan.month_cents / 100 : 5}/></label>
        </div>
        {audit.agent && <label className="block"><input type="checkbox" disabled={cadence === "versions"} checked={watch || cadence === "versions"}
          onChange={e => setWatch(e.target.checked)}/> Watch {audit.agent} versions. Use the latest production prompt and tool definitions with this audit’s model.</label>}
        <label className="block"><input name="focus" type="checkbox" defaultChecked={plan?.focus ?? false}/> Test previous findings first and adapt situations to open failure clusters when available.</label>
        <p>Each automatic run reserves its full budget for the UTC month. Calls already in progress can exceed a run budget. Pausing stops future starts.</p>
        <label className="block text-fg"><input required type="checkbox"/> I approve recurring model charges for this audit.</label>
        <button className="btn-primary" disabled={busy}>{busy ? "Saving…" : status.enabled ? "Update schedule" : "Enable schedule"}</button>
      </form>}
      <p>For notifications, choose “Scheduled audit needs attention” in <Link href="/settings/alerts/new" className="text-signal">Alerts ↗</Link></p>
    </div>}
  </>;
  if (onSaved) return <div className="text-[13px] text-fg-muted">{content}</div>;
  return <details className="card px-4 py-3 text-[13px] text-fg-muted">
    <summary className="cursor-pointer font-semibold text-fg">
      Continuous audits <span className="ml-2 font-normal text-fg-muted">{!status ? "" : status.enabled ?
        (status.next ? "Next " + new Date(status.next * 1000).toISOString().slice(0,16).replace("T"," ") + " UTC" : "Watching versions")
        : status.policy ? "Paused" : "Off"}</span>
    </summary>
    {content}
  </details>;
}
