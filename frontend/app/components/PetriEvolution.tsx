"use client";

import { useAdvancedMode } from "@/app/lib/advancedMode";
import { incidentDemo, recordDemoStep } from "@/app/lib/incidentDemo";

type Variant = {label:string; before:boolean; after:boolean};
export type Evolution = {
  ref:string;
  variants?:Variant[];
  covered?:number;
  possible?:number;
  confirmed?:boolean;
  nextVariant?:string;
  newVersions?:Record<string,number>;
};

// Same challenge, control and nearest unexplored neighbours as the refund grid.
export function demoEvolution(scan:number) {
  const grid = [[0,0],[0,2],[0,1],[1,0],[1,1],[2,0],[1,2],[2,1],[2,2]];
  const variants = grid.map(([x,y]) => ({
    label:["Receipt lost","Write rejected","Receipt delivered"][y]+" · "+(x+1)+" queued",
    before:y===2 || (y===1 && x===0),
    after:true,
  }));
  const start = (scan % 24)*2;
  return {
    covered:Math.min(start+2,grid.length),possible:grid.length,
    variants:variants.slice(start,start+2),nextVariant:variants[start+2]?.label,
    newVersions:{[scan===0?"v2.3.0":incidentDemo.baseline]:scan===0?9:scan===1?3:1},
  };
}

export function PetriEvolution({item,prior,demo,feedback,busy}:{
  item:Evolution; prior:Evolution[]; demo:boolean; busy:boolean;
  feedback?:(action:"withdraw"|"confirm")=>void;
}) {
  const [advanced] = useAdvancedMode();
  if(!item.variants || !item.possible) return null;
  const versions = Object.entries(item.newVersions ?? {});
  const older = new Set(prior.flatMap(p=>Object.keys(p.newVersions ?? {})));
  const changed = versions.some(([label])=>!older.has(label)) && older.size>0;
  const variants = Array.from(new Map([...prior].reverse().concat(item)
    .flatMap(p=>p.variants??[]).map(v=>[v.label,v])).values());
  return <details className="rounded-xl border border-line px-4 py-3"
    onToggle={e=>{if(demo && e.currentTarget.open) recordDemoStep("explored");}}>
    <summary className="cursor-pointer font-medium">
      Evolution · {item.covered}/{item.possible} variants tested
      {changed && <span className="ml-2 text-warn">New version match</span>}
      {item.confirmed && <span className="ml-2 text-signal">Team confirmed</span>}
    </summary>
    <div className="mt-3 space-y-3 text-xs">
      <p>{item.variants.length} new this scan. {item.nextVariant
        ? "Untested example — "+item.nextVariant+"."
        : "All designed combinations have been tested."} Coverage applies only to these synthetic checks.</p>
      {versions.length>0 && <p className="break-words">
        New matching traces · {versions.map(([v,n])=>v+" ("+n+")").join(", ")}
        {changed && " · Previously seen on "+[...older].join(", ")}
        <span className="block text-fg-muted">Version labels are trace signals. Confirm the behaviour before treating a match as a regression.</span>
      </p>}
      {variants.length!==item.covered && <p>Some trials have expired since this scan. Only retained trials are shown.</p>}
      <table className="w-full text-left tabular-nums">
        <thead className="text-fg-muted"><tr><th scope="col">Variation</th><th scope="col">Original</th><th scope="col">Guarded</th></tr></thead>
        <tbody>{variants.map(v=><tr key={v.label} className="border-t border-line">
          <td className="py-2 pr-2">{v.label}{item.variants?.includes(v) && <span className="ml-1 text-signal">New</span>}</td>
          {[v.before,v.after].map((pass,i)=><td key={i} className={pass?"text-ok":"text-warn"}>{pass?"Pass":"Fail"}</td>)}
        </tr>)}</tbody>
      </table>
      {advanced && <p className="text-fg-muted">Each scan compares up to two unseen combinations per pattern. Neighbours of failed checks run first. Memory spans up to 24 scans.</p>}
      {feedback && <div className="border-t border-line pt-3">
        <p className="mb-2">After independent review, flag a real weakness to prioritize future recurrences. This does not approve a draft or affect release gates.</p>
        <button type="button" className="btn-ghost" disabled={busy}
          onClick={()=>feedback(item.confirmed?"withdraw":"confirm")}>
          {item.confirmed?"Withdraw confirmation":"Confirm reviewed weakness"}
        </button>
      </div>}
    </div>
  </details>;
}
