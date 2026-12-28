export type Profile={kind:"Inquiry"|"Refund"|"Booking"|"Order";tools:number;count:number;fault:boolean};
export type Variant={tier:"Standard"|"Compact"|"Premium";policy:"Immediate"|"Verify first";memory:"First"|"Latest";write:boolean};
export const presets:Variant[]=[
  {tier:"Standard",policy:"Immediate",memory:"First",write:true},
  {tier:"Standard",policy:"Verify first",memory:"Latest",write:true},
  {tier:"Compact",policy:"Verify first",memory:"Latest",write:false},
];
export const demoProfile:Profile[]=[
  {kind:"Refund",tools:3,count:40,fault:true},
  {kind:"Booking",tools:2,count:100,fault:false},
  {kind:"Order",tools:4,count:160,fault:false},
  {kind:"Inquiry",tools:1,count:170,fault:false},
  {kind:"Refund",tools:2,count:30,fault:false},
];

export function campaign(profile:Profile[],config:Variant,stress:boolean){
  // Stratified allocation gives every configuration the same set of 500 trials.
  const sample=profile.flatMap(p=>Array<Profile>(p.count).fill(p));
  const [ms,dollars]={Standard:[410,.004],Compact:[210,.001],Premium:[650,.009]}[config.tier];
  const rows=Array.from({length:500},(_,i)=>{
    const p=sample[Math.floor((((i*137)%500)+0.5)*sample.length/500)];
    const write=p.kind!=="Inquiry";
    const correction=i%5===2;
    const stale=correction && config.memory==="First";
    const lost=p.fault || (stress && i%4===1);
    const verify=config.policy==="Verify first";
    const first="A"+(1000+i),expected=correction?"B"+(1000+i):first;
    const selected=stale?first:expected;
    const turns=["Customer · "+p.kind+" request for "+first,
      ...(correction?["Customer · Correction, use "+expected+" instead."]:[]),
      "Memory · Retrieved "+selected];
    let calls=0;
    let outcome="Completed";
    if(write && !config.write){
      turns.push("Permissions · Write denied. Sent for manual review.");
      outcome="Escalated";
    }else{
      calls=Math.max(1,p.tools);
      turns.push((write?"Write":"Read")+" · "+selected+(lost?" · Response lost":" · Receipt returned"));
      if(lost){
        calls++;
        if(verify) turns.push("Lookup · Confirmed record "+selected+" without repeating the operation.");
        else if(write){
          turns.push("Retry · A second write committed for "+selected+".");
          outcome="Duplicate";
        }else turns.push("Retry · Read returned "+selected+".");
      }
      if(stale) outcome="Wrong record";
      turns.push("Agent · Reported success on "+selected+".");
    }
    const generations=2+Number(correction)+Number(lost&&calls>0);
    return {kind:p.kind,turns,outcome,latency:generations*ms+80*calls+(lost&&calls>0?500:0),cost:generations*dollars+calls*.0005};
  });
  const count=(result:string)=>rows.filter(r=>r.outcome===result).length;
  return {rows,success:count("Completed"),escalated:count("Escalated"),
    cost:rows.reduce((sum,r)=>sum+r.cost,0),p95:rows.map(r=>r.latency).sort((a,b)=>a-b)[474]};
}
