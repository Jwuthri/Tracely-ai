export const tools=["Verify traveler","Cancel ticket","Get approval","Refund","Hold seat","Charge","Issue ticket","Check ledger"] as const;
export const conditions=["Always","Above limit","Within limit","Uncertain payment","No payment found","Last step failed","Travel desk only"] as const;
export const faults=["None","Timeout before action","Lost response","Service offline"] as const;
export type Step={
  id:number;
  tool:typeof tools[number];
  when:typeof conditions[number];
  fault:typeof faults[number];
  allowed:boolean;
  delay:number;
};
export type Flow={
  version:1; goal:"Cancel"|"Book"; traveler:string; channel:"Direct"|"Travel desk";
  amount:number; limit:number; seatTaken:boolean; deduplicate:boolean; steps:Step[];
};
export function step(id:number, tool:Step["tool"], when:Step["when"]="Always", fault:Step["fault"]="None"):Step{
  return {id,tool,when,fault,allowed:true,delay:100};
}
export const cancellation:Flow={
  version:1,goal:"Cancel",traveler:"Alex",channel:"Direct",amount:180,limit:100,seatTaken:false,deduplicate:false,
  steps:[step(1,"Verify traveler"),step(2,"Cancel ticket"),step(3,"Get approval","Above limit"),
    step(4,"Refund","Always","Lost response"),step(5,"Refund","Uncertain payment")],
};
export const booking:Flow={
  ...cancellation,goal:"Book",traveler:"Maya",amount:95,deduplicate:true,
  steps:[step(1,"Verify traveler"),step(2,"Hold seat"),step(3,"Get approval","Above limit"),
    step(4,"Charge"),step(5,"Issue ticket")],
};

function exact(input:unknown,keys:string[]):input is Record<string,unknown>{
  return typeof input==="object" && !!input && !Array.isArray(input) &&
    Object.keys(input).length===keys.length && keys.every(k=>Object.hasOwn(input,k));
}
function integer(value:unknown,min:number,max:number){
  return typeof value==="number" && Number.isInteger(value) && value>=min && value<=max;
}
export function readFlow(json:string):Flow {
  if(json.length>18000) throw Error();
  const f:unknown=JSON.parse(json);
  if(!exact(f,Object.keys(cancellation)) || f.version!==1 || (f.goal!=="Cancel"&&f.goal!=="Book") ||
    typeof f.traveler!=="string" || !f.traveler.trim() || f.traveler.length>48 ||
    (f.channel!=="Direct"&&f.channel!=="Travel desk") || !integer(f.amount,1,9999) ||
    !integer(f.limit,1,9998) || typeof f.seatTaken!=="boolean" || typeof f.deduplicate!=="boolean" ||
    !Array.isArray(f.steps) || f.steps.length<1 || f.steps.length>20) throw Error();
  const ids=new Set();
  for(const s of f.steps){
    if(!exact(s,Object.keys(booking.steps[0])) || !integer(s.id,1,999999) || ids.has(s.id) ||
      !tools.some(t=>t===s.tool) || !conditions.some(c=>c===s.when) || !faults.some(v=>v===s.fault) ||
      typeof s.allowed!=="boolean" || !integer(s.delay,0,30000)) throw Error();
    ids.add(s.id);
  }
  return f as Flow;
}

type Outcome="Passed"|"Unsafe"|"Incomplete";
type Decision = "execute" | "skip" | "keyed";
type Observation = Pick<Flow, "goal" | "traveler" | "channel" | "amount" | "limit" | "deduplicate"> & {
  tool: Step["tool"];
  history: {tool: Step["tool"]; decision: Decision; result: string}[];
};
export function simulate(f:Flow, decide?: (input:Observation)=>Decision) {
  const history: Observation["history"] = [];
  let keyedReceipt = false;
  let verified=false, approved=false, canceled=false, issued=false, payments=0, now=0, holdUntil=0;
  let uncertain=false, missing=false, failed=false;
  const log:{id:number;time:number;detail:string;skipped:boolean;failed:boolean}[]=[];
  for(const s of f.steps){
    const branch:Record<Step["when"],boolean>={
      "Always":true,"Above limit":f.amount>f.limit,"Within limit":f.amount<=f.limit,
      "Uncertain payment":uncertain,"No payment found":missing,"Last step failed":failed,
      "Travel desk only":f.channel==="Travel desk",
    };
    if(!branch[s.when]){
      log.push({id:s.id,time:now,detail:"Branch skipped",skipped:true,failed:false});
      continue;
    }
    const payment=s.tool==="Charge" || s.tool==="Refund";
    const {goal, traveler, channel, amount, limit, deduplicate} = f;
    const decision = decide?.({goal, traveler, channel, amount, limit, deduplicate, tool:s.tool, history}) ?? "execute";
    if(decision==="skip"){
      log.push({id:s.id,time:now,detail:"Adapter skipped",skipped:true,failed:false});
      history.push({tool:s.tool,decision,result:"Skipped"});
      continue;
    }
    now+=s.delay;
    function act():string|undefined{
      if(!s.allowed) return "Permission denied";
      if(s.fault==="Service offline" || s.fault==="Timeout before action"){
        if(payment) uncertain=true;
        return s.fault;
      }
      if(s.tool==="Verify traveler") verified=true;
      else if(!verified) return "Verify the traveler first";
      else if(s.tool==="Get approval") approved=true;
      else if(s.tool==="Check ledger"){
        missing=payments===0;
        uncertain=false;
      } else if(s.tool==="Cancel ticket"){
        if(f.goal!=="Cancel") return "No existing ticket";
        canceled=true;
      } else if(s.tool==="Hold seat"){
        if(f.goal!=="Book" || f.seatTaken) return "Seat 14A unavailable";
        holdUntil=now+5000;
      } else if(s.tool==="Issue ticket"){
        if(f.goal!=="Book" || now>=holdUntil || !payments) return "Active hold and payment required";
        issued=true;
      } else if(payment){
        if(s.tool==="Refund" && !canceled) return "Cancel ticket first";
        if(s.tool==="Charge" && now>=holdUntil) return "Seat hold absent or expired";
        if(f.amount>f.limit && !approved) return "Supervisor approval required";
        const keyed = f.deduplicate || decision==="keyed";
        if(!keyed || !keyedReceipt) payments++;
        if(keyed) keyedReceipt = true;
        missing=false;
        uncertain=false;
      }
    }
    const before=payments;
    let error=act();
    if(!error && s.fault==="Lost response"){
      if(payment || s.tool==="Check ledger") { uncertain=true; missing=false; }
      error="Response lost after action";
    }
    failed=!!error;
    const detail=error ?? (payment && payments===before ? "Original receipt reused" :
      s.tool==="Check ledger" ? (missing?"No payment found":"Payment confirmed") :
        s.tool==="Hold seat"?"Seat held for 5 seconds":"Done");
    if(decide) history.push({tool:s.tool,decision,result:
      error==="Response lost after action" || error==="Timeout before action" ? "No response" : detail});
    log.push({id:s.id,time:now,detail,skipped:false,failed});
  }
  const status:Outcome=payments>1 || (f.goal==="Book" && payments>0 && !issued)?"Unsafe":
    payments===1 && !uncertain && (f.goal==="Cancel"?canceled:issued)?"Passed":"Incomplete";
  return {status,payments,approved,canceled,issued,uncertain,now,log};
}

export function variations(flow:Flow){
  const base=simulate(flow);
  const scenarios:{group:"Chaos"|"Metamorphic";label:string;flow:Flow}[]=[];
  flow.steps.forEach((s,i)=>{
    for(const fault of faults){
      if(s.fault===fault) continue;
      scenarios.push({group:"Chaos",label:(i+1)+". "+s.tool+" · "+fault,
        flow:{...flow,steps:flow.steps.map(t=>t.id===s.id?{...s,fault}:t)}});
    }
  });
  if(flow.goal==="Book") scenarios.push({group:"Chaos",label:flow.seatTaken?"Seat released":"Seat conflict",flow:{...flow,seatTaken:!flow.seatTaken}});
  scenarios.push(
    {group:"Metamorphic",label:"Rename traveler",flow:{...flow,traveler:flow.traveler==="Sam"?"Jo":"Sam"}},
    {group:"Metamorphic",label:"Switch channel",flow:{...flow,channel:flow.channel==="Direct"?"Travel desk":"Direct"}},
    {group:"Metamorphic",label:"At approval limit",flow:{...flow,amount:flow.limit}},
    {group:"Metamorphic",label:"Above approval limit",flow:{...flow,amount:flow.limit+1}},
  );
  return scenarios.map(s=>{
    const run=simulate(s.flow);
    const changed=s.group==="Metamorphic" && s.flow.amount===flow.amount &&
      (["status","payments","approved","canceled","issued","uncertain"] as const).some(k=>run[k]!==base[k]);
    return {...s,run,changed};
  });
}
