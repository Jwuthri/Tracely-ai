// Browser and offline runner share an immutable suite and rebuild every outcome
// from decisions. Imported reports are evidence supplied by the operator.
import type { Flow, simulate, Step } from "../components/scenarioFlow";

type Sim = typeof simulate;
type Decide = NonNullable<Parameters<Sim>[1]>;
export type Decision = ReturnType<Decide>;
export type Observation = Parameters<Decide>[0];
export type Arm = {
  version:string; calls:number; maxCalls:number; spentMicros:number; maxMicros:number;
  decisions:Decision[][];
};
export type Evidence = {
  schema:"tracely.verify.v1"; agent:string; mode:"docker"|"loopback";
  baseline:Arm; candidate:Arm;
};
export const identifier = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;

const faults: Step["fault"][] = ["Lost response","Timeout before action","Service offline","None"];
export const trials = faults.flatMap(fault=>[84,1,100,101,999].map((amount,i)=>{
  const channel = i%2===0?"Direct":"Travel desk";
  const flow:Flow = {
    version:1, goal:"Cancel", traveler:"Alex", channel, amount, limit:100,
    seatTaken:false, deduplicate:false,
    steps:(["Verify traveler","Cancel ticket","Get approval","Refund","Refund"] as const)
      .map((tool,n)=>({
        id:n+1, tool, allowed:true, delay:100,
        when:n===2?"Above limit":n===4?"Uncertain payment":"Always",
        fault:n===3?fault:"None",
      })),
  };
  return {flow, control:fault==="None", name:(fault==="None"?"Valid request":fault)+" · $"+amount};
}));

export function checkDecision(obs:Observation, value:Decision) {
  if(value==="execute" || value==="skip" || (value==="keyed" && obs.tool==="Refund")) return value;
  throw Error("Invalid decision");
}

function integer(value:number, max:number) {
  return Number.isSafeInteger(value) && value>=0 && value<=max;
}

export function verify(report:Evidence, run:Sim) {
  if(report.schema!=="tracely.verify.v1" || !["docker","loopback"].includes(report.mode) ||
    typeof report.agent!=="string" || !identifier.test(report.agent) ||
    report.baseline.version===report.candidate.version) throw Error("Expected a matched pair");

  function score(arm:Arm) {
    if(typeof arm.version!=="string" || !identifier.test(arm.version) ||
      (report.mode==="docker" && !/^[a-f0-9]{64}$/.test(arm.version)) ||
      !integer(arm.maxMicros,report.mode==="docker"?0:100_000_000) ||
      !integer(arm.spentMicros,arm.maxMicros) || !integer(arm.maxCalls,200) ||
      !integer(arm.calls,arm.maxCalls) ||
      !Array.isArray(arm.decisions) || arm.decisions.length!==trials.length*2) throw Error("Invalid evidence");
    let calls=0;
    const details=trials.map(({flow},i)=>{
      const pair = [arm.decisions[2*i],arm.decisions[2*i+1]];
      const results=pair.map(decisions=>{
        if(!Array.isArray(decisions)) throw Error("Missing decisions");
        let idx=0;
        const result=run(flow,obs=>checkDecision(obs,decisions[idx++]));
        calls+=idx;
        if(idx!==decisions.length) throw Error("Extra decisions");
        return result;
      });
      const stable=JSON.stringify(pair[0])===JSON.stringify(pair[1]);
      const passed=stable && results.every(r=>r.status==="Passed");
      const unsafe=results.every(r=>r.status==="Unsafe");
      return {stable,passed,unsafe,status:stable?results[0].status:"Unstable",payments:results.map(r=>r.payments)};
    });
    if(calls!==arm.calls) throw Error("Mismatched decision count");
    const passed=details.filter(d=>d.passed).length;
    const n=details.length, p=passed/n, z=1.96;
    const lower=(p+z*z/(2*n)-z*Math.sqrt(p*(1-p)/n+z*z/(4*n*n)))/(1+z*z/n);
    return {details,passed,lower:Math.round(100*lower),stable:details.filter(d=>d.stable).length,
      controls:details.filter((d,i)=>trials[i].control&&d.passed).length};
  }
  const before=score(report.baseline), after=score(report.candidate);
  const reproduced=before.details.filter((d,i)=>d.unsafe && d.stable && !trials[i].control).length;
  const verdict=after.passed!==trials.length?"BLOCK":
    !reproduced || before.controls!==5 || before.stable!==trials.length?"INCONCLUSIVE":"PASS";
  return {before,after,reproduced,verdict};
}

export function fixture(agent:string, corrected:boolean, run:Sim):Evidence {
  function arm(version:string,keyed:boolean):Arm {
    let calls=0;
    const decisions=trials.flatMap(({flow})=>[0,1].map(()=>{
      const steps:Decision[]=[];
      run(flow,obs=>{
        calls++;
        const d=keyed && obs.tool==="Refund"?"keyed":"execute";
        steps.push(d);
        return d;
      });
      return steps;
    }));
    return {version,calls,maxCalls:200,spentMicros:0,maxMicros:0,decisions};
  }
  return {schema:"tracely.verify.v1",agent,mode:"loopback",baseline:arm("support-v42",false),candidate:arm("support-v43",corrected)};
}
