"use client";
import Link from "next/link";
import { incidentDemo as demo, recordDemoStep } from "@/app/lib/incidentDemo";
import { useDemoSteps } from "@/app/lib/useDemoSteps";
const steps=[
  ["reproduced","Reproduce",demo.playground],
  ["explored","Explore variants",demo.autopilot],
  ["verified","Verify fix",demo.verify],
  ["reviewed","Review release",demo.confidence],
] as const;
export function IncidentJourney(){
  const done=useDemoSteps();
  return <nav aria-label="Refund demo progress" className="card flex flex-wrap items-center gap-3 p-3 text-sm">
    <strong>{demo.id} · {demo.candidate}</strong>
    {steps.map(([id,title,href],i)=><Link key={id} className="text-signal hover:underline" href={href}>
      {done(id)?<span className="text-ok" aria-label="Completed">✓</span>:i+1} {title}
    </Link>)}
    <button className="ml-auto text-xs text-fg-muted hover:text-fg" onClick={()=>recordDemoStep("reset")}>Reset progress</button>
  </nav>;
}
