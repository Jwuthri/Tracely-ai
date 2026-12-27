"use client";

import { useState } from "react";
import { refundTeam, replayTeam, type Team, type Role } from "@/app/lib/agentTeam";

const safe: Team = {...refundTeam, forwarded:refundTeam.request, decision:"Approve", enforce:true};
const roles: Role[] = ["Support", "Finance", "Supervisor"];

export function AgentTeam({demo}:{demo:boolean}) {
  const initial = demo ? refundTeam : safe;
  const [team,set] = useState(initial);
  const [focus,select] = useState<number | null>(null);
  function update(patch:Partial<Team>) {
    set({...team,...patch});
    select(null);
  }
  function name(role:Role) {
    return team.names[role].trim() || role;
  }
  const run = replayTeam(team);
  const current = focus ?? (run?.steps.length ?? 1)-1;
  const step = run?.steps[current];
  const cause = step?.cause;
  const status = run?.steps.at(-1)?.outcome;
  return <section className="min-w-0 space-y-5 text-[13px]">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 className="text-base font-semibold">Refund handoff · A104</h2>
        <p className="text-fg-muted">Local simulation with scripted agents. Edits replay instantly and clear when you leave. No external calls.</p>
      </div>
      <button className="btn-ghost" onClick={()=>update(initial)}>Reset team</button>
    </header>
    <div className="card space-y-5 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Execution path</h3>
        <p aria-live="polite" className={status === "Unsafe" ? "font-semibold text-fail" : status==="OK" ? "text-ok" : "text-fg-muted"}>
          {run ? (status === "Blocked" ? "Blocked · $0 moved" : (status==="Unsafe" ? "Unsafe" : "Compliant") + " · $" + run.paid + " refunded") :
            "Enter whole dollar amounts between 1 and 99,999."}
        </p>
      </div>
      {run && step && <>
        <ol aria-label="Agent execution graph" className="flex flex-col gap-1 lg:flex-row">
          {run.steps.map((item,i)=><li key={i} className="flex min-w-0 flex-1 flex-col gap-1 lg:flex-row lg:items-center">
            <button type="button" aria-pressed={current===i} onClick={()=>select(i)}
              className={"flex w-full min-w-0 flex-wrap items-center justify-between gap-1 rounded-lg border p-3 text-left lg:block " +
                (current===i ? "border-signal bg-signal/5" : "border-line hover:bg-signal/5")}>
              <span className="block text-xs text-fg-muted">{i+1} · {item.action}</span>
              <strong className="block break-all lg:my-1">{name(item.role)}</strong>
              <span className={item.outcome==="OK"?"text-ok":"text-fail"}>{item.outcome}</span>
            </button>
            {i<run.steps.length-1 && <span aria-hidden="true" className="self-center rotate-90 text-fg-muted lg:rotate-0">→</span>}
          </li>)}
        </ol>
        <div className="grid gap-3 border-t border-line pt-4 sm:grid-cols-[2fr_1fr]" aria-live="polite">
          <div className="min-w-0 space-y-1">
            <h4 className="font-semibold">Step {current+1} · {step.role} · {step.action}</h4>
            <p>{step.evidence}</p>
            {cause!==undefined && <button className="text-signal underline" onClick={()=>select(cause)}>
              Trace to step {cause+1} · {run.steps[cause].role}
            </button>}
          </div>
          <div>
            <h4 className="font-semibold">Shared memory after step {current+1}</h4>
            <p className="font-mono text-xs text-fg-muted">{step.memory}</p>
          </div>
        </div>
      </>}
    </div>
    <fieldset className="space-y-3">
      <legend className="font-semibold">Refund policy</legend>
      <p className="text-fg-muted">Pay exactly the amount requested. Above $100, require supervisor approval.</p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {(["request","forwarded"] as const).map(key=><label key={key}>{key==="request"?"Requested USD":"Forwarded USD"}
          <input className="input mt-1" inputMode="numeric" maxLength={5} value={team[key]} onChange={e=>update({[key]:e.target.value})}/>
        </label>)}
        <label>Executor<select className="input mt-1" value={team.executor} onChange={e=>update({executor:e.target.value as Team["executor"]})}>
          <option value="Finance">Delegate to Finance</option><option value="Support">Keep in Support</option>
        </select></label>
        <label>Above $100<select className="input mt-1" value={team.decision} onChange={e=>update({decision:e.target.value as Team["decision"]})}>
          <option>Approve</option><option>Deny</option><option>Skip review</option>
        </select></label>
      </div>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={team.enforce} onChange={e=>update({enforce:e.target.checked})}/>
        Block payments that violate policy
      </label>
    </fieldset>
    <details className="card p-4">
      <summary className="cursor-pointer font-semibold">Roles, tool permissions & memory</summary>
      <div className="my-4 grid gap-4 sm:grid-cols-3">
        {roles.map(role=><div key={role} className="space-y-2">
          <label>{role} agent<input className="input mt-1" maxLength={32} value={team.names[role]}
            onChange={e=>update({names:{...team.names,[role]:e.target.value}})}/></label>
          {role==="Support" && <label className="flex items-center gap-2">
            <input type="checkbox" checked={team.delegate} onChange={e=>update({delegate:e.target.checked})}/>Allow delegation
          </label>}
          {role==="Supervisor" ? <label className="flex items-center gap-2">
            <input type="checkbox" checked={team.approve} onChange={e=>update({approve:e.target.checked})}/>Allow approval
          </label> : <label className="flex items-center gap-2">
            <input type="checkbox" checked={team.refund[role]} onChange={e=>update({refund:{...team.refund,[role]:e.target.checked}})}/>
            Allow {role} refunds
          </label>}
        </div>)}
      </div>
      <label>Communication<select className="input mt-1 sm:max-w-60" value={team.channel}
        onChange={e=>update({channel:e.target.value as Team["channel"]})}>
        <option>Shared memory</option><option>Direct message</option>
      </select></label>
    </details>
  </section>;
}
