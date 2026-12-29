// One fictional case shared by the reliability workspace and its investigation steps.
export const incidentDemo = {
  id: "INC-204",
  agent: "support-bot",
  trace: "demo-refund-204",
  order: "ORD-204",
  amount: 84,
  count: 12,
  home: "/home?demo=1",
  playground: "/audits/playground?demo=1",
  verify: "/audits/verify?demo=1",
  guide: "/guide?demo=1",
  autopilot: "/audits/autopilot?demo=1",
  investigate: "/findings?tab=investigate&autopilot=1&demo=1",
  replay: "/reliability/replay?demo=1",
  benchmark: "/calibration?view=benchmark&demo=1",
  workspace: "/reliability?demo=1&tab=overview",
  confidence: "/gates?demo=1&confidence=1",
  baseline: "v2.4.0",
  candidate: "v2.5.0",
  release: "/reliability?demo=1&tab=release#preflight",
} as const;

// Keep fictional evidence tab-local. Never send these flags to a release API.
export type DemoStep = "reproduced" | "explored" | "verified" | "reviewed";
const demoKey="tracely.INC-204.v2.5.0";
let memory="";
export function demoSnapshot() {
  try { return sessionStorage.getItem(demoKey) ?? memory; } catch { return memory; }
}
export function recordDemoStep(step:DemoStep | "reset", done=true) {
  const steps=new Set(demoSnapshot().split(",").filter(Boolean));
  if(step==="reset") steps.clear();
  else if(done) steps.add(step);
  else steps.delete(step);
  if(!steps.has("verified")) steps.delete("reviewed");
  memory=[...steps].join(",");
  try { sessionStorage.setItem(demoKey,memory); } catch { /* Private browser */ }
  window.dispatchEvent(new Event(demoKey));
}
export function subscribeDemo(update:()=>void) {
  window.addEventListener(demoKey,update);
  return ()=>window.removeEventListener(demoKey,update);
}
