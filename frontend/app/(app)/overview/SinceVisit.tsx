"use client";

import { useEffect, useState } from "react";
import { TimeAgo } from "@/app/components/TimeAgo";
import { count } from "../trends/series";

type Snapshot = { at: string; issues: number; incidents: number; gate: string | null };

function difference(current: Snapshot, previous: Snapshot) {
  const changes: string[] = [];
  for (const field of ["incidents", "issues"] as const) {
    const delta = current[field] - previous[field];
    if (!delta) continue;
    const noun = Math.abs(delta) === 1 ? field.slice(0, -1) : field;
    changes.push(`${count(Math.abs(delta))} ${delta > 0 ? "more" : "fewer"} open ${noun}`);
  }
  if (current.gate !== previous.gate)
    changes.push(current.gate ? `latest CI gate changed to ${current.gate.replaceAll("_", " ")}` : "no recent CI gate");
  return changes.join(" · ") || "Open counts and latest gate status unchanged";
}

// Store only counts and status, never issue names, agent names or trace data.
export function SinceVisit({ current, user, project }: { current: Snapshot; user: string; project: string }) {
  const key = "tracely.overview.v1:" + JSON.stringify([user, project]);
  const [previous, setPrevious] = useState<Snapshot | null>(null);
  useEffect(() => {
    try {
      const last = JSON.parse(localStorage.getItem(key) || "null");
      // Ignore repeated effects and stale entries restored by back navigation.
      if (Date.parse(last?.at) >= Date.parse(current.at)) return;
      if (Number.isFinite(Date.parse(last?.at)) && Number.isSafeInteger(last.issues) && Number.isSafeInteger(last.incidents))
        setPrevious(last);
      localStorage.setItem(key, JSON.stringify(current));
    } catch {
      // Storage may be disabled or contain a damaged snapshot.
      try { localStorage.setItem(key, JSON.stringify(current)); } catch {}
    }
  }, [key, current]);
  return previous && (
    <p className="mt-1 text-[13px] text-fg-muted">
      Since your last visit <TimeAgo ts={previous.at} /> · {difference(current, previous)}
    </p>
  );
}
