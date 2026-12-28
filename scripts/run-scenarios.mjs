// Node 22.18+. Only the operator supplies executable arguments, never the suite.
import { spawnSync } from "node:child_process";
import { readFileSync, statSync } from "node:fs";
import { readFlow, simulate } from "../frontend/app/components/scenarioFlow.ts";

function run([path, separator, command, ...args]) {
  if (!path || separator !== "--" || !command) {
    throw Error("Usage: node scripts/run-scenarios.mjs suite.json -- python adapter.py");
  }
  const file = statSync(path);
  if (!file.isFile() || file.size > 2_000_000) throw Error("Expected a JSON file up to 2 MB");
  const data = JSON.parse(readFileSync(path, "utf8"));
  const items = Array.isArray(data) ? data : [data];
  if (!items.length || items.length > 100) throw Error("Expected 1 to 100 scenarios");
  const flows = items.map((item, i) => {
    try {
      return readFlow(JSON.stringify(item));
    } catch {
      throw Error(`Invalid scenario ${i + 1}`);
    }
  });

  function decide(observation) {
    const result = spawnSync(command, args, {
      input: JSON.stringify(observation) + "\n",
      encoding: "utf8", timeout: 30_000, killSignal: "SIGKILL", maxBuffer: 16_384,
    });
    if (result.error || result.status !== 0) throw Error("Adapter failed or timed out");
    const decision = result.stdout.trim();
    if (decision === "execute" || decision === "skip") return decision;
    if (decision === "keyed" && ["Charge", "Refund"].includes(observation.tool)) return decision;
    throw Error("Invalid adapter decision");
  }

  const results = flows.map((flow, i) => {
    const {status, payments, log} = simulate(flow, decide);
    return {scenario:i + 1, status, payments, steps:log};
  });
  console.log(JSON.stringify(results, null, 2));
  return results.every(r => r.status === "Passed") ? 0 : 1;
}

try {
  process.exitCode = run(process.argv.slice(2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 2;
}
