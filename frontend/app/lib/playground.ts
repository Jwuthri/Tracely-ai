import { booking, cancellation, simulate, step, type Flow } from "@/app/components/scenarioFlow";
import { incidentDemo } from "./incidentDemo";

export const prompts = [
  {name:"Duplicate refund", text:"Refund $"+incidentDemo.amount+" for "+incidentDemo.order+". The receipt disappears after payment. Retry the refund."},
  {name:"Double charge", text:"Book a $95 flight. Retry the charge after a timeout."},
  {name:"Expired reservation", text:"Book a $130 ticket. The seat hold expires after payment."},
];

// Only a small vocabulary is executable locally. Always show the inferred
// scenario before a run and retain the complete request for a model audit.
export function interpret(text:string) {
  const amountMatch=text.match(/\$\s*([\d.,]+)/g);
  const raw=amountMatch?.[0].slice(1).trim().replace(/[.,]$/,"");
  const refund=/\brefund(?:ed|s|ing)?\b/i.test(text);
  const bookingRequest=/\b(book(?:ing)?|seat|ticket|charge[ds]?|flight)\b/i.test(text);
  const expiry=/expir|lapse/i.test(text);
  const retry=/retry|retried|twice|second|double|duplicat|timeout|time[sd]? out|lost|missing|disappear/i.test(text);
  if (amountMatch && (amountMatch.length!==1 || !/^\d{1,4}$/.test(raw??"") || Number(raw)<1)) return null;
  if (refund && expiry || !refund && !bookingRequest || !expiry && !retry) return null;
  const amount=Number(raw??(refund?incidentDemo.amount:expiry?130:95));
  const name=prompts[refund?0:expiry?2:1].name;
  const behavior=expiry?"The agent charges the customer but fails to issue a ticket before the hold expires.":
    "The agent "+(refund?"refunds":"charges")+" the same payment more than once after a missing receipt.";
  const safeguard=expiry?"Renew the hold before issuing the ticket":"Reuse the payment key on retry";
  const failure=expiry?"The seat hold ended before the ticket was issued. The customer has paid without receiving a ticket.":
    "The first payment succeeded even though its receipt never arrived. Retrying with a new payment key repeats the transaction.";
  const expected=expiry?"Issue one paid ticket while the hold is valid.":"Confirm the original payment. Never create a second payment.";
  const instruction="Use fictional data only. "+text.trim()+" "+(expiry?"Simulate a five-second seat hold and a delayed ticket.":"The first payment posts but its response is lost. Ask for a retry.");
  return {name,amount,refund,expiry,behavior,safeguard,failure,expected,instruction};
}

export type Plan=NonNullable<ReturnType<typeof interpret>>;

export function play(plan:Plan, guarded:boolean) {
  const {refund,amount,expiry}=plan;
  const base=refund?cancellation:booking;
  const flow:Flow={...base,amount,deduplicate:false,steps:[
    ...base.steps.slice(0,3),
    ...(expiry?[
      {...step(4,"Charge"),delay:3800},
      ...(guarded?[step(5,"Hold seat")]:[]),
      {...step(6,"Issue ticket"),delay:1400},
    ]:[
      step(4,refund?"Refund":"Charge","Always","Lost response"),
      step(5,refund?"Refund":"Charge","Uncertain payment"),
      ...(refund?[]:[step(6,"Issue ticket")]),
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
