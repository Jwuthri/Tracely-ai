"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, useTransition } from "react";
import { IconChevron } from "@/app/components/icons";
import { TRIGGERS, type TriggerId } from "@/app/lib/alerts";
import { severityTone, type Inbox, type Incident } from "./types";

const stamp = (iso: string) => new Date(iso).toISOString().slice(0, 16).replace("T", " ") + " UTC";

function duration(start: string, end: string) {
  const minutes = Math.max(0, Math.floor((Date.parse(end) - Date.parse(start)) / 60000));
  if (minutes < 1) return "<1m";
  if (minutes < 60) return minutes + "m";
  if (minutes < 1440) return Math.floor(minutes / 60) + "h " + minutes % 60 + "m";
  return Math.floor(minutes / 1440) + "d " + Math.floor(minutes % 1440 / 60) + "h";
}

const control = "min-h-9 max-w-full rounded-md border border-line bg-ink-900 px-2.5 text-[13px] text-fg hover:border-line-bright";
const link = "text-[13px] font-medium text-signal hover:underline";

function Actions({ row, data }: { row: Incident; data: Inbox }) {
  const router = useRouter();
  const [error, setError] = useState("");
  const [pending, startTransition] = useTransition();
  function act(action: string, value = "") {
    setError("");
    startTransition(async () => {
      try {
        const result = await fetch(`/api/incidents/${row.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json", "X-Expected-Project": data.project_id },
          body: JSON.stringify({ action, value }),
        });
        if (!result.ok) {
          const body = await result.json().catch(() => null);
          setError(result.status === 409 && typeof body?.detail === "string" ? body.detail
            : "Couldn’t update this incident. Refresh the inbox and try again.");
          return;
        }
        router.refresh();
      } catch {
        setError("Couldn’t reach Tracely. Check your connection and try again.");
      }
    });
  }
  return (
    <div>
      <fieldset className="flex flex-wrap items-center gap-2 disabled:opacity-60" disabled={pending} aria-label="Triage">
        {!row.acknowledged && <button className="btn-primary text-[13px]" onClick={() => act("acknowledge")}>Acknowledge</button>}
        <select aria-label="Assignee" className={control} value={row.assignee ?? ""}
          onChange={e => act("assign", e.target.value)}>
          <option value="">Unassigned</option>
          {row.assignee && !data.members[row.assignee] && <option disabled value={row.assignee}>Former member</option>}
          {Object.entries(data.members).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
        <select aria-label="Severity" className={control} value={row.severity} onChange={e => act("severity", e.target.value)}>
          <option value="high">High severity</option><option value="medium">Medium severity</option><option value="low">Low severity</option>
        </select>
        {row.snoozed_until ? <button className={control} onClick={() => act("snooze", "0")}>Unsnooze</button>
          : <select aria-label="Snooze" value="" className={control} onChange={e => act("snooze", e.target.value)}>
            <option disabled value="">Snooze…</option>
            {[1, 4, 24].map(h => <option key={h} value={h}>For {h}h</option>)}
          </select>}
        {row.manual_resolution && <button className={control} onClick={() => act("resolve")}>Resolve</button>}
      </fieldset>
      {error && <p role="alert" className="mt-2 text-sm text-fail">{error}</p>}
      <p className="mt-2 text-xs text-fg-muted">{row.snoozed_until
        ? "Snoozed until " + stamp(row.snoozed_until) + "."
        : "Snoozing pauses repeat notifications."} {!row.manual_resolution && "Resolves automatically on recovery."}</p>
    </div>
  );
}

export function Rows({ data, focus }: { data: Inbox; focus?: string }) {
  const router = useRouter();
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) router.refresh(); }, 60_000);
    return () => clearInterval(timer);
  }, [router]);
  if (!data.items.length) return null;
  const name = (id: string) => id === "local" ? "Local user" : data.members[id] ?? "Former member";
  return (
    <div className="card divide-y divide-line overflow-hidden">
      {data.items.map(row => (
        <details className="group scroll-mt-20" key={row.id} id={row.id} open={row.id === focus || undefined}>
          <summary className="grid cursor-pointer list-none grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 px-4 py-4 hover:bg-hilite/[0.03] sm:grid-cols-[5rem_minmax(0,1fr)_8rem_5rem_auto] [&::-webkit-details-marker]:hidden">
            <span className={`text-xs font-semibold capitalize ${severityTone[row.severity]}`}>{row.severity}</span>
            <span className="col-span-2 row-start-2 min-w-0 sm:col-span-1 sm:row-start-auto">
              <strong className="block truncate text-sm font-semibold">{row.name}{row.agent && <span className="font-normal text-fg-muted"> · {row.agent}</span>}</strong>
              <span className="mt-0.5 block truncate text-[13px] text-fg-muted">{row.summary}</span>
            </span>
            <span className="truncate text-xs text-fg-muted">{row.assignee ? name(row.assignee) : "Unassigned"}</span>
            <span className="text-right font-mono text-xs text-fg-muted" title="Duration">{duration(row.opened_at, row.resolved_at ?? data.now)}</span>
            <IconChevron aria-hidden className="col-start-3 row-start-2 ml-auto h-4 w-4 text-fg-muted group-open:rotate-90 sm:col-auto sm:row-auto" />
          </summary>
          <div className="space-y-4 border-t border-line bg-ink-900/50 px-4 py-5 sm:pl-8">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
              <strong className="break-words text-sm">{TRIGGERS[row.trigger as TriggerId]?.label ?? row.trigger} · {row.agent || "Workspace"}</strong>
              {row.evidence && <Link href={row.evidence} prefetch={false} className={link}>View evidence →</Link>}
              {row.monitor_id && <Link href={`/settings/alerts/${row.monitor_id}`} prefetch={false} className={link}>Alert rule →</Link>}
            </div>
            <div>
              <p className="text-sm [overflow-wrap:anywhere]">{row.summary}</p>
              <p className="mt-1 text-xs text-fg-muted">
                {row.observations} {row.manual_resolution ? "event" : "breaching check"}{row.observations !== 1 && "s"} · Last observed {stamp(row.last_seen_at)}
              </p>
            </div>
            {!row.resolved_at && <Actions row={row} data={data} />}
            <ol aria-label="Timeline" className="space-y-2 border-l border-line pl-4 text-[13px]">
              {row.timeline.map((event, i) => (
                <li key={i} className="relative before:absolute before:-left-[19px] before:top-1.5 before:size-1.5 before:rounded-full before:bg-fg-muted">
                  <time className="mr-3 inline-block font-mono text-[11px] text-fg-muted" dateTime={event.at}>{stamp(event.at)}</time>
                  {event.label}{event.to && " to " + name(event.to)}{event.actor && " · " + name(event.actor)}
                  {event.detail && event.detail !== row.summary && <p className="text-fg-muted [overflow-wrap:anywhere]">{event.detail}</p>}
                </li>
              ))}
            </ol>
          </div>
        </details>
      ))}
    </div>
  );
}
