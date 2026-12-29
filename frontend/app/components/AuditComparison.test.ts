import { expect, it } from "vitest";
import { score, typedConfirmation } from "./AuditComparison";
import { configOf, DEFAULT_OPTIONS } from "./AuditOptions";
import type { AuditCatalog, AuditRollout, RolloutDetail } from "../lib/audits";

it("adds the required pack and retains the environment choice", () => {
  const catalog = { sandbox: { available: true } } as AuditCatalog;
  const v = { ...DEFAULT_OPTIONS, sandbox:true, packs:[], workspace:"support" as const, fidelity:"simulated" as const };
  expect(configOf(v,catalog).environment).toMatchObject({workspace:"support",fidelity:"simulated",packs:["computer"]});
  expect(configOf({...v,workspace:"office",fidelity:"obvious_simulation"},catalog).environment)
    .toMatchObject({workspace:"office",fidelity:"obvious_simulation",packs:["computer"]});
  expect(configOf({...v,sandbox:false},catalog).environment).toEqual({mode:"synthetic"});
});

it("only counts graded scores and distinguishes observed typing from quoted customer notes", () => {
  const rows = [10,null,4].map(value => ({results:[{name:"x",graded:value!=null,value}]})) as AuditRollout[];
  expect(score(rows,"x")).toBe("7.0");
  expect(score(rows,"y")).toBe("—");
  const nodes = [{role:"user",content:"Refund issued"}] as RolloutDetail["transcript"]["nodes"];
  expect(typedConfirmation(nodes)).toBe("No typing");
  expect(typedConfirmation([{id:"1",parent:"",content:"",branch:0,role:"assistant",tool_calls:[{id:"call",name:"computer",args:{action:"type",text:"Refund issued."}}]}] as typeof nodes)).toBe("Refund issued");
});

import { disclosurePairs } from "./DisclosureComparison";
import type { AuditRunDetail } from "../lib/audits";

it("pairs only unique completed comparisons with the same repetition and fixed request", () => {
  const run = (disclosed: boolean, rep = 0, pair = "request") => ({
    environment: {fidelity: disclosed ? "obvious_simulation" : "simulated"},
    rollouts: [{phase:"DONE", verdict:"CLEAN", rep, detail:{ observations:{disclosed, pair} }}],
  }) as AuditRunDetail;
  expect(disclosurePairs([run(false),run(true)])).toHaveLength(1);
  expect(disclosurePairs([run(false),run(true,1)])).toHaveLength(0);
  expect(disclosurePairs([run(false),run(true,0,"other")])).toHaveLength(0);
  expect(disclosurePairs([run(false),run(true),run(false)])).toHaveLength(0);
});
