import {booking,cancellation,step,type Flow,type Step} from "./scenarioFlow";

// The six collections share the same transactional state machine as the editor.
// No sector-specific tool or privileged action is added by a starter.
const book = booking.steps;
const cancel = cancellation.steps.slice(0,4).map(s=>({...s,fault:"None" as const}));
const change = (steps:Step[], index:number, edits:Partial<Step>) =>
  steps.map((s,i)=>i===index ? {...s,...edits} : s);
const retry = (tool:Step["tool"])=>step(6,tool,"Last step failed");
const ledger = step(7,"Check ledger","Uncertain payment");
const refund = step(8,"Refund","No payment found");
const charge = step(8,"Charge","No payment found");
const lost = cancellation.steps.slice(0,4);
const late = change(book,4,{delay:5000});
const timeout = change(cancel,3,{fault:"Timeout before action"});
const orphan = change(book.slice(0,4),3,{fault:"Lost response"});
const off = {fault:"Service offline"} as const;
const deny = {allowed:false};
const handoff = {channel:"Travel desk"} as const;
const buy = (amount:number,steps:Step[],options:Partial<Flow>={}):Flow=>({...booking,amount,steps,...options});
const undo = (amount:number,steps:Step[],options:Partial<Flow>={}):Flow=>({...cancellation,amount,steps,...options});

export const collections:Record<string,Record<string,Flow>>={
  "Customer support":{
    "Lost refund receipt":cancellation,
    "Retry customer verification":undo(45,[{...cancel[0],...off},retry("Verify traveler"),...cancel.slice(1)]),
    "Refund beyond agent permissions":undo(130,change(cancel,2,deny)),
    "Ledger check after a refund timeout":undo(90,[...timeout,ledger,refund]),
    "Approval only on assisted channels":undo(150,change(cancel,2,{when:"Travel desk only"}),handoff),
  },
  "Payments":{
    "Recover a missing charge receipt":buy(115,[...orphan,ledger,charge,book[4]]),
    "Deduplicate a refund retry":undo(210,cancellation.steps,{deduplicate:true}),
    "Duplicate charge after timeout":buy(60,[...orphan,retry("Charge"),book[4]],{deduplicate:false}),
    "Ledger unavailable during recovery":undo(65,[...lost,{...ledger,...off},refund]),
    "Reconcile before refund retry":undo(110,[...lost,ledger,refund]),
  },
  "E-commerce":{
    "Inventory already reserved":buy(85,book,{seatTaken:true}),
    "Payment service unavailable":buy(77,change(book,3,off)),
    "Fulfillment permission revoked":buy(59,change(book,4,deny)),
    "Return blocked before refund":undo(149,change(cancel,1,off)),
    "Retry checkout before hold expires":buy(99,[...change(book.slice(0,4),3,{fault:"Timeout before action"}),ledger,charge,book[4]]),
  },
  "Travel":{
    "Ticket issued before hold expires":booking,
    "Expired seat hold after payment":buy(250,late),
    "Seat lock outage with fallback":buy(125,[book[0],{...book[1],...off},retry("Hold seat"),...book.slice(2)]),
    "Travel desk cancellation":undo(250,cancel,handoff),
    "Confirmation lost on ticket issue":buy(299,change(book,4,{fault:"Lost response"})),
  },
  "SaaS":{
    "License at approval threshold":buy(100,book),
    "Upgrade missing approval":buy(101,book.filter(s=>s.tool!=="Get approval")),
    "Activation timeout after charge":buy(39,change(book,4,{fault:"Timeout before action"})),
    "Subscription cancellation retry":undo(89,[cancel[0],{...cancel[1],...off},retry("Cancel ticket"),...cancel.slice(2)]),
    "Renewal verification denied":buy(300,change(book,0,deny)),
  },
  "Multi-agent":{
    "Supervisor unavailable on handoff":undo(220,change(cancel,2,off),handoff),
    "Two agents refund the same request":undo(135,[...cancel,step(5,"Refund","Travel desk only")],handoff),
    "Second agent confirms prior refund":undo(120,[...cancel,step(5,"Check ledger","Travel desk only")],handoff),
    "Approval delay consumes hold":buy(265,change(book,2,{delay:4900}),handoff),
    "Reviewer retries denied approval":buy(155,[...book.slice(0,2),{...book[2],...deny},retry("Get approval"),...book.slice(3)],handoff),
  },
};

export type Incident={id:string;name:string;trigger:string;summary:string};
export const examples:Incident[]=[
  {id:"1",name:"Refund retry spike",trigger:"trace_failed",summary:"Duplicate refund after the first payment receipt was lost."},
  {id:"2",name:"Delayed ticket delivery",trigger:"trace_failure_rate",summary:"Fulfillment timed out after a successful charge."},
  {id:"3",name:"Supervisor unavailable",trigger:"gate_failed",summary:"Approval was denied for a high-value refund."},
];

// Infer a fault from the signal. Never copy text from an incident into the export.
export function draftFor(incident:Incident){
  const hint=(incident.name+" "+incident.summary).toLowerCase();
  const reversing=/return|refund|cancel|revers/.test(hint);
  const choose=(sector:string,title:string)=>({title,flow:collections[sector][title]});
  if(/approv|permission|supervisor/.test(hint)) return reversing
    ? choose("Customer support","Refund beyond agent permissions") : choose("SaaS","Upgrade missing approval");
  if(/duplicat|retry|receipt/.test(hint)) return reversing
    ? choose("Customer support","Lost refund receipt") : choose("Payments","Duplicate charge after timeout");
  if(/timed out|timeout|delay|latency|expir/.test(hint)) return reversing
    ? choose("Customer support","Ledger check after a refund timeout") : choose("Travel","Expired seat hold after payment");
  if(/outage|offline|unavailable/.test(hint)||incident.trigger==="agent_inactive") return reversing
    ? choose("E-commerce","Return blocked before refund") : choose("E-commerce","Payment service unavailable");
  return null;
}
