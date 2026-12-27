"use client";

import { useState } from "react";
import Link from "next/link";
import { BUDGET_RECIPE } from "@/app/lib/alerts";
import { useRouter } from "next/navigation";
import { usd } from "@/app/components/ops-format";
import type { CostReport } from "@/app/lib/costs";
import { count } from "./series";

type Props = Pick<CostReport, "month" | "can_edit" | "project_id">;

function cents(text: string) {
  // Accept dollars and up to two decimal places. No rounding a user's threshold.
  if (!/^(?:\d+|\d*\.\d{1,2})$/.test(text)) return null;
  const amount = Math.round(Number(text) * 100);
  return amount >= 1 && amount <= 1_000_000_000 ? amount : null;
}

export function MonthlyBudget({ month, can_edit, project_id }: Props) {
  const router = useRouter();
  const [editing, setEditing] = useState(false);
  const [input, setInput] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const budget = month.budget_cents === null ? null : month.budget_cents / 100;
  const spent = month.application_usd + month.evaluation_usd;
  const forecast = month.forecast_usd;
  // Drop floating-point noise without rounding sub-cent model charges to cents.
  const remainder = budget === null ? 0 : Number((budget - spent).toFixed(9));
  const used = budget ? Number((spent / budget).toFixed(12)) : 0;
  const warning = !budget ? "" : remainder <= 0 ? "Budget reached"
    : forecast !== null && forecast > budget ? "Projected over budget"
    : used >= .8 ? "Approaching budget" : "";

  async function save(value: number | null) {
    setSaving(true);
    setError("");
    try {
      const res = await fetch("/api/trends/costs/budget", {
        method: "PUT",
        headers: { "Content-Type": "application/json", "X-Expected-Project": project_id },
        body: JSON.stringify({ budget_cents: value }),
      });
      if (!res.ok) {
        setError(res.status === 409 ? "Workspace changed. Reload before editing the budget."
          : res.status === 403 ? "Only an owner or admin can edit this budget."
          : "Couldn’t save this budget. Try again.");
        return;
      }
      setEditing(false);
      router.refresh();
    } catch {
      setError("Couldn’t save this budget. Check your connection and try again.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section aria-label="Monthly budget" className="card min-w-0 px-5 py-4 text-[13px] tabular-nums">
      <div className="grid grid-cols-2 items-start gap-x-4 gap-y-3 lg:grid-cols-[1.2fr_1fr_1.5fr]">
        <div>
          <h2 className="text-fg-muted">This month · UTC</h2>
          <strong className="block font-display text-xl font-semibold tracking-tight">{usd(spent)}</strong>
          <p className="text-xs text-fg-muted">{usd(month.application_usd)} app · {usd(month.evaluation_usd)} judges</p>
        </div>
        <div>
          <h3 className="text-fg-muted">Month-end forecast</h3>
          <strong className="block font-display text-xl font-semibold tracking-tight">{forecast === null ? "—" : usd(forecast)}</strong>
          <p className="text-xs text-fg-muted">{forecast === null ? "Needs a day of priced usage" : "Based on daily spend so far"}</p>
        </div>
        <div className="col-span-2 lg:col-span-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-fg-muted">{budget ? <><b className="font-medium text-fg">{Math.floor(used * 100)}%</b> of {usd(budget)} budget</> : "No monthly budget"}</span>
            {can_edit && !editing && <button type="button" className="text-signal hover:underline"
              onClick={() => { setInput(budget ? budget.toFixed(2) : ""); setError(""); setEditing(true); }}>
              {budget ? "Edit budget" : "Set budget"}
            </button>}
          </div>
          {budget ? <>
            <div aria-hidden="true" className="my-2.5 h-1.5 overflow-hidden rounded-full bg-ink-600">
              <div style={{ width: Math.min(100, used * 100) + "%" }}
                className={`h-full rounded-full ${used >= 1 ? "bg-fail" : warning ? "bg-warn" : "bg-signal"}`} />
            </div>
            <p role="status" className={`text-xs ${used >= 1 ? "text-fail" : warning ? "text-warn" : "text-fg-muted"}`}>
              {warning || "Within budget"} · {usd(Math.abs(remainder))} {remainder < 0 ? "over" : "remaining"}
            </p>
            {can_edit && <Link className="mt-1 inline-block text-xs text-signal hover:underline"
              href={`/settings/alerts/new?recipe=${BUDGET_RECIPE}`}>Create budget alert →</Link>}
          </> : <p className="mt-1 text-xs text-fg-muted">Monitor application and judge spending together.</p>}
        </div>
      </div>
      {month.unpriced > 0 && <p className="mt-2 text-xs text-warn">Monthly totals exclude {count(month.unpriced)} unpriced {month.unpriced === 1 ? "call" : "calls"}.</p>}
      {can_edit && editing && (
        <form className="mt-4 border-t border-line pt-4" onSubmit={e => {
          e.preventDefault();
          const value = cents(input.trim());
          if (value === null) setError("Enter $0.01 to $10,000,000 with up to two decimal places.");
          else void save(value);
        }}>
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex flex-wrap items-center gap-2">Monthly budget (USD)
              <input autoFocus inputMode="decimal" autoComplete="off" value={input} disabled={saving}
                className="input max-w-36" onChange={e => setInput(e.target.value)} />
            </label>
            <button className="btn-primary" disabled={saving} type="submit">{saving ? "Saving…" : "Save"}</button>
            <button className="btn-ghost" disabled={saving} type="button" onClick={() => setEditing(false)}>Cancel</button>
            {budget && <button className="text-fail hover:underline" disabled={saving} type="button" onClick={() => save(null)}>Remove budget</button>}
          </div>
          <p className="mt-2 text-xs text-fg-muted">Everyone in this workspace sees a warning here at 80% or when projected spending exceeds the budget. Spending continues.</p>
          {error && <p role="alert" className="mt-2 text-warn">{error}</p>}
        </form>
      )}
    </section>
  );
}
