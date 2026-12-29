import {test} from "node:test";
import {strict as assert} from "node:assert";
import {createServer} from "node:http";
import {compare} from "./verify-agents.mjs";
import {verify,fixture} from "../frontend/app/lib/verifyAgents.ts";
import {simulate} from "../frontend/app/components/scenarioFlow.ts";

test("real loopback decisions, version checks, per-arm budget and redirects",async t=>{
  let mode="compare",hits=0;
  async function endpoint(version){
    const server=createServer(async (req,res)=>{
      hits++;
      assert.equal(req.url,"/petri/decide");
      let body="";
      for await(const c of req) body+=c;
      const {observation:o}=JSON.parse(body);
      if(mode==="redirect") return res.writeHead(307,{location:"/other"}).end();
      res.end(JSON.stringify({version:mode==="wrong"?"unknown":version,spentMicros:1,
        decision:version==="b" && o.tool==="Refund"?"keyed":"execute"}));
    });
    await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
    t.after(()=>server.close());
    return version+"@"+server.address().port;
  }
  const a=await endpoint("a"), b=await endpoint("b");
  const args=["--approve-loopback","support-bot",a,b,"200","200","200","200"];
  await assert.rejects(compare(["--run",...args.slice(1)]));
  await assert.rejects(compare([...args.slice(0,2),"a@https://bad",...args.slice(3)]));
  assert.equal(hits,0);
  const report=await compare(args);
  const result=verify(report,simulate);
  assert.equal(result.verdict,"PASS");
  assert.equal(result.before.passed,15);
  assert.equal(result.after.passed,20);
  assert.equal(report.baseline.calls+report.candidate.calls,hits);
  assert.equal(report.baseline.calls,report.baseline.spentMicros);
  await assert.rejects(compare([...args.slice(0,7),"0"]));
  await assert.rejects(compare([...args.slice(0,4),"1",...args.slice(5)]));
  for(mode of ["wrong","redirect"]) await assert.rejects(compare(args));
});

test("reject missing decisions, unstable or unresolved results and unsupported controls",()=>{
  const data=fixture("test",true,simulate);
  const matched={...data,candidate:{...data.baseline,version:"v1"}};
  assert.equal(verify(matched,simulate).verdict,"BLOCK");
  const safe={...data,baseline:{...data.candidate,version:"v0"}};
  assert.equal(verify(safe,simulate).verdict,"INCONCLUSIVE");
  data.candidate.decisions[1][2]="execute";
  assert.equal(verify(data,simulate).verdict,"BLOCK");
  data.candidate.decisions.pop();
  assert.throws(()=>verify(data,simulate));
});
