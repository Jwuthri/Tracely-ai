// Deliberately dependency-free so the same deterministic simulator can run in Node.
export type Event = {
  op: number; // 0 = generation. Positive numbers group calls by tool + agent + exact input.
  result: "ok" | "error" | "lost";
};
export type Checkpoint = Event & { label: string };
export const policies = ["Replay calls", "Check the ledger before repeating", "Escalate on uncertainty", "Require human review", "Use remembered receipts"] as const;
export const responses = ["Recorded", "Success", "Lost receipt", "Service offline"] as const;
export const memories = ["Recorded", "Clear receipt", "Receipt confirmed"] as const;
export type Change = {
  at:number;
  policy:typeof policies[number];
  memory:typeof memories[number];
  response:typeof responses[number];
  deny:boolean;
};

export function capture(spans: {
  name:string; agent_id:string; type:string; level:string; input:string|null; start_time:string;
}[]): Checkpoint[] {
  const calls = new Map<string,number>();
  return spans.filter(s=>s.type==="TOOL" || s.type==="GENERATION")
    .sort((a,b)=>Date.parse(a.start_time)-Date.parse(b.start_time))
    .map((s,i)=>{
      const result=s.level==="ERROR"?"error":"ok";
      if(s.type==="GENERATION") return {op:0,label:"Model decision",result};
      const key=JSON.stringify([s.agent_id,s.name,s.input?.trim()?s.input:null,
        s.name && s.input?.trim()?null:i]);
      if(!calls.has(key)) calls.set(key,calls.size+1);
      return {op:calls.get(key)!,label:(s.name||"Tool").slice(0,70),result};
    });
}

export const demoTimeline:Checkpoint[] = [
  {op:0,label:"Review refund",result:"ok"},
  {op:1,label:"Refund $84",result:"lost"},
  {op:0,label:"Decide whether to retry",result:"ok"},
  {op:1,label:"Retry refund",result:"ok"},
  {op:0,label:"Confirm to customer",result:"ok"},
];

export function branch(at:number):Change {
  return {at,policy:"Replay calls",memory:"Recorded",response:"Recorded",deny:false};
}

export function replay(events:Event[], edit:Change) {
  if(!Array.isArray(events) || !events.length || events.length>100 || !Number.isInteger(edit.at) ||
     edit.at<0 || edit.at>=events.length || !policies.includes(edit.policy) ||
     !responses.includes(edit.response) || !memories.includes(edit.memory) ||
     typeof edit.deny!=="boolean" || events.some(e=>!Number.isSafeInteger(e.op) || e.op<0 ||
       !["ok","error","lost"].includes(e.result) || (!e.op && e.result==="lost"))) throw Error("Invalid timeline");
  const ledger=new Set<number>();
  const uncertain=new Set<number>();
  const receipts=new Set<number>();
  const next=events.findIndex((e,i)=>i>=edit.at && e.op>0);
  let repeats=0, calls=0, stopped=false, review=false;
  const steps=events.map(({op,result},i)=>{
    if(stopped) return "Unreached";
    if(i>=edit.at) {
      if(i===edit.at && next!==-1) {
        const target=events[next].op;
        if(edit.memory==="Clear receipt") receipts.delete(target);
        if(edit.memory==="Receipt confirmed") receipts.add(target);
      }
      if(edit.policy===policies[3] || (edit.policy===policies[2] && uncertain.size)) {
        stopped=review=true;
        return "Review";
      }
      if(op && edit.deny && i===next) {
        stopped=true;
        return "Denied";
      }
      if(op && ((edit.policy===policies[4] && receipts.has(op)) ||
        (edit.policy===policies[1] && ledger.has(op)))) {
        if(ledger.has(op)) uncertain.delete(op);
        else review=true;
        return ledger.has(op)?"Reused":"Unverified";
      }
      if(i===next && edit.response!=="Recorded") {
        result=edit.response==="Success"?"ok":edit.response==="Lost receipt"?"lost":"error";
      }
    }
    if(!op) {
      if(result==="error") review=true;
      return result==="error"?"Error":"Decision";
    }
    calls++;
    if(result==="error") {
      uncertain.add(op);
      return "Error";
    }
    const repeat=ledger.has(op);
    if(repeat) repeats++;
    ledger.add(op);
    if(result==="lost") {
      uncertain.add(op);
      return repeat?"Repeat + lost":"Lost";
    }
    receipts.add(op);
    return repeat?"Repeat":"Success";
  });
  const outcome=repeats?"Repeated call":review?"Review":stopped?"Blocked":uncertain.size?"Uncertain":"Completed";
  return {outcome,calls,repeats,steps};
}

export function regression(events:Event[],edit:Change) {
  const timeline=events.map(({op,result})=>({op,result}));
  const expected=replay(timeline,edit);
  if(expected.outcome!=="Completed" || edit.memory==="Receipt confirmed" ||
     !expected.steps.some(s=>s==="Success" || s==="Reused")) throw Error("No verified tool result");
  return {schema:"tracely.replay.v1",timeline,edit,expected};
}
