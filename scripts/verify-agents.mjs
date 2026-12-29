// Trusted local CI runner. Never resolves an operator URL on a Tracely server.
import {createHash} from "node:crypto";
import {readFileSync, realpathSync, statSync} from "node:fs";
import {pathToFileURL} from "node:url";
import {request} from "node:http";
import {simulate} from "../frontend/app/components/scenarioFlow.ts";
import {checkDecision, identifier, trials, verify} from "../frontend/app/lib/verifyAgents.ts";
import {isolated} from "./petri-preflight.mjs";

function limit(s,max) {
  if(!/^\d+$/.test(s) || Number(s)>max) throw Error("Invalid budget or port");
  return Number(s);
}

function local(port,payload,timeout) {
  // Fixed host, path, body and method. No proxies, credentials or redirect following.
  return new Promise((resolve,reject)=>{
    const req=request({host:"127.0.0.1",path:"/petri/decide",port,agent:false,
      method:"POST",headers:{"Content-Type":"application/json"}},res=>{
      const chunks=[];
      let bytes=0;
      res.on("error",reject);
      res.on("data",chunk=>{
        if((bytes+=chunk.length)>4096) res.destroy(Error("Response too large"));
        else chunks.push(chunk);
      });
      res.on("end",()=>{
        try {
          if(res.statusCode!==200) throw Error("Endpoint unavailable");
          resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")));
        } catch(e) {reject(e);}
      });
    });
    const timer=setTimeout(()=>req.destroy(Error("Decision timeout")),timeout);
    req.on("close",()=>clearTimeout(timer));
    req.on("error",reject);
    req.end(JSON.stringify(payload));
  });
}

function target(mode,spec,cap,spend) {
  const maxCalls=limit(cap,200), maxMicros=limit(spend,mode==="docker"?0:100_000_000);
  if(!maxCalls) throw Error("No decisions approved");
  let code,port,version;
  if(mode==="docker"){
    const stat=statSync(spec);
    if(!stat.isFile() || stat.size>100000 || !spec.endsWith(".py")) throw Error("Invalid adapter");
    code=readFileSync(spec,"utf8");
    if(!code.trim()) throw Error("Empty adapter");
    version=createHash("sha256").update(code).digest("hex");
  } else {
    const parts=spec.split("@");
    version=parts[0];
    port=limit(parts[1],65535);
    if(parts.length!==2 || !identifier.test(version) || port<1024) throw Error("Invalid endpoint");
  }
  const arm={version,maxCalls,maxMicros,calls:0,spentMicros:0,decisions:[]};
  return {arm,port,async decide(obs,timeout) {
    if(++arm.calls>maxCalls) throw Error("Decision budget exceeded");
    if(code) return isolated(code,obs,timeout);
    const remainingMicros=maxMicros-arm.spentMicros;
    const reply=await local(port,{version,observation:obs,remainingMicros},timeout);
    if(reply.version!==version || !Number.isSafeInteger(reply.spentMicros) ||
      reply.spentMicros<0 || reply.spentMicros>remainingMicros) throw Error("Endpoint evidence rejected");
    arm.spentMicros+=reply.spentMicros;
    return checkDecision(obs,reply.decision);
  }};
}

export async function compare(args) {
  const [approval,agent,base,head,baseCalls,headCalls,baseSpend,headSpend]=args;
  if(args.length!==8 || !["--approve-docker","--approve-loopback"].includes(approval)
    || !identifier.test(agent)) throw Error("Explicit budgets and approval required");
  const mode=approval.slice("--approve-".length);
  const a=target(mode,base,baseCalls,baseSpend), b=target(mode,head,headCalls,headSpend);
  if(a.arm.version===b.arm.version || (a.port && a.port===b.port)) throw Error("Choose distinct targets");
  const deadline=Date.now()+600000;
  for(const {flow} of trials){
    for(let rep=0;rep<2;rep++) for(const t of [a,b]){
      const steps=[];
      // The simulator is synchronous. Replay the bounded prefix to ask the adapter
      // exactly once for each eligible step, after all earlier decisions are known.
      for(;;){
        const left=deadline-Date.now();
        if(left<=0) throw Error("Time budget exceeded");
        let idx=0, pending;
        const pause=Symbol();
        try {
          simulate(flow,obs=>{
            if(idx<steps.length) return steps[idx++];
            pending=obs;
            throw pause;
          });
          break;
        } catch(e){if(e!==pause) throw e;}
        steps.push(await t.decide(pending,Math.min(left,10000)));
      }
      t.arm.decisions.push(steps);
    }
  }
  return {schema:"tracely.verify.v1",mode,agent,baseline:a.arm,candidate:b.arm};
}

if(process.argv[1] && import.meta.url===pathToFileURL(realpathSync(process.argv[1])).href){
  try{
    const report=await compare(process.argv.slice(2));
    const {verdict}=verify(report,simulate);
    console.log(JSON.stringify(report));
    console.error(verdict);
    process.exitCode=verdict==="PASS"?0:1;
  } catch {
    console.error("Verification incomplete. Check approvals, pinned image, target revisions and budgets. No verdict.");
    process.exitCode=2;
  }
}
