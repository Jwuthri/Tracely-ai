"use client";

import Link from "next/link";
import { useState } from "react";
import type { Audit } from "@/app/lib/audits";
import { AuditSchedule, type ScheduleStatus } from "./AuditSchedule";

export type ScheduleSummary = {
  audit_id: string;
  enabled: boolean;
  reserved: number;
  next: number | null;
  policy: NonNullable<ScheduleStatus["policy"]>;
  notice?: string;
};

const money = (cents: number) => "$" + (cents / 100).toFixed(2);
function trigger({ policy }: ScheduleSummary) {
  if (policy.cadence === "versions") return "New versions only";
  const when = policy.cadence === "daily" ? "Daily" : "Mondays";
  return when + " at " + String(policy.hour).padStart(2, "0") + ":00 UTC" + (policy.watch_versions ? " + new versions" : "");
}

type Props = { audits: Audit[]; demo: boolean; schedules: ScheduleSummary[] | null };

export function AuditAutomation({ audits, demo, schedules }: Props) {
  if (!audits.length) return <div className="card px-6 py-10 text-center">
    <h2 className="font-semibold">Schedule your first audit</h2>
    <p className="mb-5 mt-2 text-sm text-fg-muted">Save an audit and enable a seed to run it on a schedule.</p>
    <Link className="btn-primary" href="/audits?tab=audits&new=1">Create audit</Link>
  </div>;
  if (!schedules) return <p className="card p-5 text-sm text-warn" role="alert">Schedules couldn’t load. Refresh to try again.</p>;
  return <ScheduleList key={demo ? "demo" : "live"} audits={audits} demo={demo} schedules={schedules} />;
}

function ScheduleList({ audits, demo, schedules }: Props & { schedules: ScheduleSummary[] }) {
  const [editing, setEditing] = useState("");
  const [changes, setChanges] = useState<Record<string, ScheduleSummary>>({});
  const byId = new Map(schedules.map(s => [s.audit_id, s]));
  const rows = audits.map(audit => ({ audit, plan: changes[audit.id] ?? byId.get(audit.id) }));
  const active = rows.filter(r => r.plan?.enabled).length;
  const reserved = rows.reduce((total, r) => total + (r.plan?.reserved ?? 0), 0);
  return <section aria-label="Continuous audits" className="card text-[13px] text-fg-muted">
    <header className="flex flex-wrap items-start justify-between gap-3 px-5 py-4">
      <div>
        <h2 className="text-base font-semibold text-fg">Continuous audits</h2>
        <p className="mt-1">{demo ? "Example schedules only. No runs or charges." :
          "Run daily, on Mondays or when a new agent version appears. Automatic runs require approval."}</p>
      </div>
      <div className="flex gap-4 tabular-nums">
        <p><strong className="block text-lg text-fg">{active} / {rows.length}</strong>Active</p>
        <p><strong className="block text-lg text-fg">{money(reserved)}</strong>Reserved this month</p>
      </div>
    </header>
    {rows.map(({audit, plan}) => {
      const open = editing === audit.id;
      const state = plan ? plan.enabled ? "Active" : "Paused" : "Manual";
      return <article key={audit.id} className="border-t border-line px-5 py-4">
        <div className="grid grid-cols-2 items-start gap-3 lg:grid-cols-[1.3fr_1fr_1fr_auto]">
          <div className="col-span-2 min-w-0 lg:col-span-1">
            <h3 className="break-words font-semibold text-fg">{audit.name}</h3>
            <span className={plan?.enabled ? "text-ok" : plan ? "text-warn" : ""}>{state}</span>
            {audit.agent && <span className="break-all"> · {audit.agent}</span>}
          </div>
          <div>
            <p className="text-fg">{plan ? trigger(plan) : "No schedule"}</p>
            {plan?.enabled && plan.next != null && <p>Next {new Date(plan.next * 1000).toISOString().slice(0, 10)}</p>}
            {plan?.policy.focus && <p>Previous findings first</p>}
          </div>
          <div className="tabular-nums">
            {plan && <>
              <p className="text-fg">{money(plan.reserved)} / {money(plan.policy.month_cents)} monthly</p>
              <p>{money(plan.policy.run_cents)} per run</p>
              <div className="mt-2 h-1 max-w-40 overflow-hidden rounded bg-ink-600">
                <div className="h-full bg-signal" style={{width: Math.min(100, plan.reserved / plan.policy.month_cents * 100) + "%"}} />
              </div>
            </>}
          </div>
          {!demo && <button aria-expanded={open} aria-label={(open ? "Close " : "Manage ") + audit.name} className="btn-ghost justify-self-start" type="button"
            onClick={() => setEditing(open ? "" : audit.id)}>
            {open ? "Close" : "Manage"}
          </button>}
        </div>
        {!open && plan?.notice && <p className="mt-2">{plan.notice}</p>}
        {open && !demo && <AuditSchedule audit={audit} onSaved={status => {
          if (status.policy) {
            const updated = {...status, audit_id: audit.id, policy: status.policy};
            setChanges(previous => ({...previous, [audit.id]: updated}));
          }
        }} />}
      </article>;
    })}
  </section>;
}
