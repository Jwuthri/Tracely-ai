// Run with a trusted copy of this file, never the copy from a pull request.
import { spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { appendFileSync, realpathSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { readFlow, simulate } from "../frontend/app/components/scenarioFlow.ts";

const IMAGE = "python@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df";
const bootstrap = `import sys, io, json
source, observation = json.load(sys.stdin)
sys.stdin = io.StringIO(json.dumps(observation) + "\\n")
exec(compile(source, "adapter.py", "exec"), {"__name__": "__main__"})`;

function git(...args) {
  const r = spawnSync("git", args, {
    encoding: "utf8", timeout: 15000, maxBuffer: 4_000_000,
    env: { PATH: process.env.PATH, GIT_NO_REPLACE_OBJECTS: "1" },
  });
  if (r.status !== 0 || r.error) throw Error("Cannot read both commits or the base suite");
  return r.stdout;
}

function pathValid(s) {
  return typeof s === "string" && /^[\w.][\w. /-]{0,199}$/.test(s)
    && !s.split("/").some(segment => [".", ".."].includes(segment));
}

export function select(config, files) {
  const suites = config?.suites;
  if (!Array.isArray(suites) || !suites.length || suites.length > 20) {
    throw Error("Expected 1–20 suites");
  }
  const names = new Set();
  for (const s of suites) {
    if (typeof s.name !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,63}$/.test(s.name)
        || names.has(s.name) || !pathValid(s.adapter) || !s.adapter.endsWith(".py")
        || !pathValid(s.scenarios) || !s.scenarios.endsWith(".json")
        || !Array.isArray(s.paths) || !s.paths.length || !s.paths.every(pathValid)) {
      throw Error("Invalid preflight suite");
    }
    names.add(s.name);
  }
  const matched = new Set();
  for (const file of files) {
    const hits = suites.filter(s => file === s.adapter || file === s.scenarios ||
      s.paths.some(p => p.endsWith("/") ? file.startsWith(p) : file === p));
    if (!hits.length || file === ".tracely/preflight.json") return suites;
    hits.forEach(s => matched.add(s));
  }
  return matched.size ? suites.filter(s => matched.has(s)) : suites;
}

export function isolated(source, observation, timeout = 10000) {
  const name = "petri-" + randomUUID();
  const r = spawnSync("docker", ["run", "--name", name, "--rm", "--pull=never", "-i",
    "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
    "--pids-limit=12", "--memory=128m", "--memory-swap=128m", "--cpus=0.5",
    "--user=65534:65534", "--log-driver=none", "--ulimit", "cpu=5:6",
    IMAGE, "python3", "-IBS", "-c", bootstrap], {
    input: JSON.stringify([source, observation]), encoding: "utf8", timeout,
    killSignal: "SIGKILL", maxBuffer: 16384,
  });
  if (r.error || r.status !== 0) {
    spawnSync("docker", ["rm", "-f", name], {timeout: 10000, stdio: "ignore"});
    throw Error("Adapter unavailable, failed or exceeded its budget");
  }
  const d = r.stdout.trim();
  if (d === "execute" || d === "skip" ||
      (d === "keyed" && ["Refund","Charge"].includes(observation.tool))) return d;
  throw Error("Invalid adapter decision");
}

export function compare(base, head, run = isolated, baselineRef = base) {
  const start = Date.now();
  for (const ref of new Set([base,head,baselineRef])) {
    if (!/^[a-f0-9]{40}$/.test(ref) || git("rev-parse","--verify",ref+"^{commit}").trim() !== ref)
      throw Error("Use full commit IDs");
  }
  if (base === head || baselineRef === head) throw Error("Choose two distinct commits");
  const files = git("diff","--no-ext-diff","--no-renames","--name-only","-z",base+"..."+head)
    .split("\0").filter(Boolean);
  const config = JSON.parse(git("show",base+":.tracely/preflight.json"));
  // A deployed revision older than the PR base can differ in unrelated paths.
  const suites = select(config, baselineRef === base ? files : []);
  const results = [];
  let decisions = 0;
  for (const suite of suites) {
    const data = JSON.parse(git("show",base+":"+suite.scenarios));
    const flows = Array.isArray(data) ? data : [data];
    if (!flows.length || results.length + flows.length > 100) throw Error("Expected 1–100 scenarios in total");
    const sources = [baselineRef,head].map(ref => git("show",ref+":"+suite.adapter));
    if (sources.some(s => !s.trim() || s.length > 100000)) throw Error("Adapter must be 1–100000 characters");
    for (const [index, item] of flows.entries()) {
      const flow = readFlow(JSON.stringify(item));
      const [baseline, candidate] = sources.map(source => {
        const {status,payments} = simulate(flow, observation => {
          const remaining = 300000 - (Date.now()-start);
          if (++decisions > 500 || remaining < 1) throw Error("Job budget exhausted");
          return run(source, observation, Math.min(remaining,10000));
        });
        return {status,payments};
      });
      results.push({suite:suite.name, scenario:index+1, baseline,candidate});
    }
  }
  const verdict = results.length && results.every(row=>row.candidate.status==="Passed") ? "PASS" : "BLOCK";
  return {schema:"tracely.preflight.v1",base,baselineRef,head,verdict,decisions,elapsedMs:Date.now()-start,modelSpendUsd:0,results};
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const report = compare(process.argv[2], process.argv[3], isolated, process.argv[4] || undefined);
    if (process.env.GITHUB_STEP_SUMMARY) {
      const summary = ["### Petri preflight · "+report.verdict, "",
        "Baseline " + report.baselineRef + " → Candidate " + report.head, "",
        "| Suite | Scenario | Base | Candidate | Payments (base → candidate) |",
        "|---|---:|---|---|---|", ...report.results.map(r =>
          "| "+r.suite+" | "+r.scenario+" | "+r.baseline.status+" | "+r.candidate.status+" | "+r.baseline.payments+" → "+r.candidate.payments+" |")];
      appendFileSync(process.env.GITHUB_STEP_SUMMARY,summary.join("\n")+"\n");
    }
    console.log(JSON.stringify(report,null,2));
    process.exitCode = report.verdict === "PASS" ? 0 : 1;
  } catch {
    console.error("Preflight incomplete. Check the base manifest, refs, Docker image, adapter decisions and execution limits.");
    process.exitCode = 2;
  }
}
