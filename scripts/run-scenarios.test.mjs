import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { booking, cancellation } from "../frontend/app/components/scenarioFlow.ts";

function check(data, ...adapter) {
  const dir = mkdtempSync(join(tmpdir(), "tracely-suite-"));
  try {
    const file = join(dir, "suite.json");
    writeFileSync(file, JSON.stringify(data));
    return spawnSync(process.execPath, ["run-scenarios.mjs", file, "--", ...adapter],
      {cwd:import.meta.dirname, encoding:"utf8"});
  } finally {
    rmSync(dir, {recursive:true,force:true});
  }
}
const python = ["python3", "-c"];
test("one payment per workflow with a shared key", () => {
  const result = check([booking,cancellation], "python3", "scenario_adapter.py");
  assert.equal(result.status,0,result.stderr);
  assert.deepEqual(JSON.parse(result.stdout).map(r=>r.payments),[1,1]);
});
test("an unprotected retry fails, with no advance disclosure of faults", () => {
  const result = check(cancellation,...python,`import sys,json
o=json.load(sys.stdin)
assert not {"fault","allowed","steps","seatTaken"} & o.keys()
if len(o["history"])==4: assert o["history"][-1]["result"]=="No response"
print("execute")`);
  assert.equal(result.status,1,result.stderr);
  assert.equal(JSON.parse(result.stdout)[0].status,"Unsafe");
});
test("a key on the retry alone cannot protect the first payment", () => {
  assert.equal(check(cancellation,...python,'import json,sys;print("keyed" if len(json.load(sys.stdin)["history"])==4 else "execute")').status,1);
});
test("reject empty suites, malformed scenarios, missing adapters and invalid actions", () => {
  for (const data of [[],[booking,{}], {...booking,steps:[]}]) {
    assert.equal(check(data,...python,'print("execute")').status,2);
  }
  assert.equal(check(booking,"does-not-exist-tracely").status,2);
  assert.equal(check(booking,...python,'print("keyed")').status,2);
  assert.equal(check(booking,...python,'print("skip")').status,1);
});
