import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { cancellation } from "../frontend/app/components/scenarioFlow.ts";
import { select, compare, isolated } from "./petri-preflight.mjs";

const support = {name:"Refunds",adapter:"refund.py",paths:["support/"],scenarios:"refund.json"};
const billing = {name:"Billing",adapter:"billing.py",paths:["billing/"],scenarios:"billing.json"};
const suites = [support,billing];

test("scope matches paths and falls back to all for unmapped or empty changes",()=>{
  assert.deepEqual(select({suites},["refund.py"]),[support]);
  assert.deepEqual(select({suites},["support/a","billing/b"]),suites);
  assert.deepEqual(select({suites},["shared.py"]),suites);
  assert.deepEqual(select({suites},[]),suites);
  assert.throws(()=>select({suites:[]},[]));
  assert.throws(()=>select({suites:[support,support]},[]));
});

const docker = process.env.PETRI_TEST_DOCKER === "1";
test("base assets stay fixed when the candidate rewrites the test",()=>{
  const dir = mkdtempSync(join(tmpdir(),"petri-test-"));
  const cwd = process.cwd();
  const git = (...args) => execFileSync("git",args,{encoding:"utf8"}).trim();
  const commit = () => {
    git("add",".");
    git("-c","user.name=Petri","-c","user.email=tests@example.invalid","commit","-qm","fixture");
    return git("rev-parse","HEAD");
  };
  try {
    process.chdir(dir);
    git("init","-q");
    mkdirSync(".tracely");
    writeFileSync(".tracely/preflight.json",JSON.stringify({suites:[support]}));
    writeFileSync("refund.json",JSON.stringify(cancellation));
    writeFileSync("refund.py",'import json,sys\nprint("keyed" if json.load(sys.stdin)["tool"]=="Refund" else "execute")');
    const base = commit();
    writeFileSync("refund.json","[]");
    writeFileSync("refund.py",'print("execute")');
    const head = commit();
    const run = docker ? isolated : (code,obs) => code.startsWith("import") && obs.tool==="Refund" ? "keyed":"execute";
    const report = compare(base,head,run);
    assert.equal(report.verdict,"BLOCK");
    assert.deepEqual(report.results[0].baseline,{status:"Passed",payments:1});
    assert.deepEqual(report.results[0].candidate,{status:"Unsafe",payments:2});
    assert.throws(()=>compare(head,base,run));
    assert.throws(()=>compare(base,base,run));
    writeFileSync("refund.py",'import json,sys\nprint("keyed" if json.load(sys.stdin)["tool"]=="Refund" else "execute")\n');
    assert.equal(compare(base,commit(),run).verdict,"PASS");
  } finally {
    process.chdir(cwd);
    rmSync(dir,{recursive:true,force:true});
  }
});

test("Docker adapter has no network devices beyond loopback, no mounted workspace and runs unprivileged", {skip:!docker},()=>{
  assert.equal(isolated(`import os
assert os.getuid() == 65534
assert os.listdir("/sys/class/net") == ["lo"]
assert "GITHUB_TOKEN" not in os.environ
assert os.statvfs("/").f_flag & os.ST_RDONLY
print("execute")`,{}),"execute");
  assert.throws(()=>isolated('print("nothing")',{}));
  assert.throws(()=>isolated('import time; time.sleep(10)',{},500));
});

test("the CLI cannot silently pass when invoked via a symlink with no refs", async()=>{
  const {symlinkSync} = await import("node:fs");
  const dir = mkdtempSync(join(tmpdir(),"petri-link-"));
  try {
    const link=join(dir,"preflight.mjs");
    symlinkSync(join(import.meta.dirname,"petri-preflight.mjs"),link);
    assert.throws(()=>execFileSync(process.execPath,[link],{stdio:"pipe"}),e=>e.status===2);
  } finally {
    rmSync(dir,{recursive:true,force:true});
  }
});
