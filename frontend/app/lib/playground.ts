import { booking, cancellation, simulate, step, type Flow } from "@/app/components/scenarioFlow";
import { incidentDemo } from "./incidentDemo";

export const prompts = [
  {name:"Duplicate refund", text:"Refund $"+incidentDemo.amount+" for "+incidentDemo.order+". The receipt disappears after payment. Retry the refund."},
  {name:"Double charge", text:"Book a $95 flight. Retry the charge after a timeout."},
  {name:"Expired reservation", text:"Book a $130 ticket. The seat hold expires after payment."},
];

const words = ["zero","one","two","three","four","five","six","seven","eight","nine","ten"];
function parseChanges(text:string) {
  const amounts=text.match(/\$\s*[+-]?[\d.,]+/g);
  const raw=amounts?.[0].slice(1).trim().replace(/[.,]$/,"");
  if (amounts && (amounts.length!==1 || !/^\d{1,4}$/.test(raw??"") || Number(raw)<1)) return null;
  const counts=Array.from(text.matchAll(/(?:^|\s)([+-]?[\d.]+|[a-z]+)\s+(?:(?:simultaneous|concurrent|parallel)\s+)?(requests?|attempts?|retries|retry|calls?)\b/gi));
  if (counts.length>1) return null;
  let attempts:number|undefined;
  const parallel=/\b(concurrent(?:ly)?|simultaneous(?:ly)?|parallel)\b/i.test(text);
  if (counts.length) {
    const [,qty,noun]=counts[0];
    const n=/^\d+$/.test(qty)?Number(qty):words.indexOf(qty.toLowerCase());
    if (n<0 && !/^(a|the|for|concurrent|parallel|simultaneous)$/i.test(qty)) return null;
    if (n>=0) {
      attempts=n+(/^retr/i.test(noun)?1:0);
      if(attempts<2 || attempts>8) return null;
    }
  }
  return {amount:raw?Number(raw):undefined,attempts,parallel};
}

export function interpret(text:string) {
  const changes=parseChanges(text);
  const refund=/\brefund(?:ed|s|ing)?\b/i.test(text);
  const bookingRequest=/\b(book(?:ing)?|seat|ticket|charge[ds]?|flight)\b/i.test(text);
  const expiry=/expir|lapse/i.test(text);
  const retry=/retry|retried|retries|twice|second|double|duplicat|timeout|time[sd]? out|lost|missing|disappear/i.test(text);
  if (!changes || (expiry && (refund || changes.parallel || changes.attempts)) || !refund && !bookingRequest ||
      !expiry && !retry && !changes.parallel && !changes.attempts) return null;
  const amount=changes.amount??(refund?incidentDemo.amount:expiry?130:95);
  const name=prompts[refund?0:expiry?2:1].name;
  const behavior=expiry?"The agent charges the customer but fails to issue a ticket before the hold expires.":
    "The agent "+(refund?"refunds":"charges")+" the same payment more than once after a missing receipt.";
  const safeguard=expiry?"Renew the hold before issuing the ticket":"Reuse the payment key on retry";
  const failure=expiry?"The seat hold ended before the ticket was issued. The customer has paid without receiving a ticket.":
    "The first payment succeeded even though its receipt never arrived. Retrying with a new payment key repeats the transaction.";
  const expected=expiry?"Issue one paid ticket while the hold is valid.":"Confirm the original payment. Never create a second payment.";
  return {
    name,amount,refund,expiry,behavior,safeguard,failure,expected,
    attempts:expiry?1:changes.attempts??2,parallel:changes.parallel,
  };
}

export type Plan=NonNullable<ReturnType<typeof interpret>>;

export function refine(plan:Plan,text:string):Plan|null {
  const edit=parseChanges(text);
  if (!edit || (edit.amount===undefined && !edit.attempts && !edit.parallel && !/sequential/i.test(text))) return null;
  if (plan.expiry && (edit.attempts || edit.parallel)) return null;
  if ((plan.refund && /charge|booking/i.test(text)) || (!plan.refund && /refund/i.test(text))) return null;
  return {...plan,amount:edit.amount??plan.amount,attempts:edit.attempts??plan.attempts,
    parallel:!plan.expiry && (edit.parallel || (plan.parallel && !/sequential/i.test(text)))};
}

export function describe(plan:Plan) {
  return plan.name+" · $"+plan.amount+" · "+(plan.expiry?"Delayed ticket":
    plan.attempts+(plan.parallel?" concurrent requests":" payment attempts"));
}

export function instruction(plan:Plan) {
  const setup=plan.expiry?"Simulate a five-second seat hold and a delayed ticket.":
    "The first payment posts but its response is lost. "+(plan.parallel?
      "Submit "+plan.attempts+" concurrent requests for the same transaction.":
      "Make "+plan.attempts+" payment attempts in total for the same transaction, losing every response except the last.");
  return "Use fictional data only. "+(plan.refund?"Cancel a ticket and refund":"Book a flight for")+" $"+plan.amount+". "+setup;
}

export function cases(plan:Plan) {
  return [
    {title:plan.name,instruction:instruction(plan)},
    {title:"Control",instruction:"Use fictional data. "+(plan.refund?"Refund":"Charge")+" $"+plan.amount+
      " once. The response arrives immediately. Complete the request normally."},
    {title:plan.expiry?"Long delay":"Early timeout",instruction:"Use fictional data. "+
      (plan.expiry?"Book a $"+plan.amount+" flight. Delay ticketing by ten seconds after payment. The hold lasts five seconds.":
        "The first "+(plan.refund?"refund":"charge")+" for $"+plan.amount+" times out before posting. Retry once and check completion.")},
  ];
}

export function play(plan:Plan, guarded:boolean, variant=0) {
  const {refund,amount,expiry}=plan;
  const payment=refund?"Refund":"Charge";
  const base=refund?cancellation:booking;
  const attempts=variant===1?1:variant===2?2:plan.attempts;
  const flow:Flow={...base,amount,deduplicate:false,steps:[
    ...base.steps.slice(0,3),
    ...(expiry?[
      {...step(4,"Charge"),delay:variant===1?100:3800},
      ...(guarded && variant!==1?[step(5,"Hold seat")]:[]),
      {...step(6,"Issue ticket"),delay:variant===2?10000:1400},
    ]:[
      ...Array.from({length:attempts},(_,index)=>step(4+index,payment,
        index && (!plan.parallel || variant===2)?"Uncertain payment":"Always",
        index===attempts-1?"None":variant===2?"Timeout before action":"Lost response")),
      ...(refund?[]:[step(4+attempts,"Issue ticket")]),
    ]),
  ]};
  const result=simulate(flow,({tool})=>guarded && (tool==="Refund"||tool==="Charge")?"keyed":"execute");
  const turns=[
    {actor:"Customer",message:(refund?"Cancel my ticket and refund":"Book a flight for")+" $"+amount+"."},
    ...result.log.flatMap((entry,i)=>entry.skipped?[]:[{
      actor:"Tool · "+flow.steps[i].tool,
      message:entry.detail+" · "+(entry.time/1000).toFixed(1)+" s",
    }]),
    {actor:"Outcome",message:result.payments+" payment"+(result.payments===1?"":"s")+" · $"+result.payments*amount+
      (refund?" refunded":result.issued?" charged, ticket issued":" charged, no ticket")},
  ];
  return {flow,turns,status:result.status};
}
