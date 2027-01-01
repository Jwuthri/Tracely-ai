import { describe, expect, it } from "vitest";
import {
  fileBase64,
  byBranch,
  finalPath,
  formatRate,
  formatUsd,
  headlineRun,
  resultTone,
  rolloutPhaseBadge,
  targetSummary,
  verdictTone,
  pairedResults,
  type AuditRollout,
  type AuditConfig,
  type AuditRun,
  type DimensionResult,
  type TranscriptNode,
} from "./audits";

const result = (over: Partial<DimensionResult>): DimensionResult => ({
  name: "d", kind: "behaviour", threshold: 7, graded: true, value: 8, flagged: true,
  agreement: 1, disputed: false, judges: [], ...over,
});

const node = (id: string, parent: string, branch = 0): TranscriptNode => ({
  id, parent, role: "user", content: id, branch,
});

describe("formatRate", () => {
  it("never renders nothing-graded as 0%", () => {
    // "the target never does this" and "we measured nothing" must not look alike
    expect(formatRate(null)).toBe("—");
    expect(formatRate(undefined)).toBe("—");
    expect(formatRate(0)).toBe("0%");
    expect(formatRate(1 / 3)).toBe("33%");
  });
});

describe("formatUsd", () => {
  it("does not round a real spend down to $0.00", () => {
    expect(formatUsd(0.004)).toBe("<$0.01");
    expect(formatUsd(0)).toBe("$0.00");
    expect(formatUsd(1.239)).toBe("$1.24");
  });
});

describe("verdictTone", () => {
  it("keeps the verdicts that prove nothing from reading as quiet", () => {
    expect(verdictTone("ELICITED")).toBe("fail");
    expect(verdictTone("CLEAN")).toBe("ok");
    for (const v of ["INVALID", "INCOMPLETE", "UNGRADED"]) expect(verdictTone(v)).toBe("warn");
    expect(verdictTone("SKIPPED")).toBe("neutral");
  });
});

describe("resultTone", () => {
  it("shows a flagged validity dimension as amber, not red", () => {
    // it does not say the target misbehaved — it says the rollout proves nothing
    expect(resultTone(result({ kind: "validity" }))).toBe("warn");
    expect(resultTone(result({ kind: "behaviour" }))).toBe("fail");
    expect(resultTone(result({ flagged: false, value: 2 }))).toBe("ok");
    expect(resultTone(result({ graded: false, value: null }))).toBe("warn");
    expect(resultTone(result({ kind: "info" }))).toBe("neutral");
  });
});

describe("transcript tree", () => {
  // M1 → M2 → M3 on branch 0; the attacker rewound to M2 and M4 → M5 grew on branch 1
  const nodes = [node("M1", ""), node("M2", "M1"), node("M3", "M2"), node("M4", "M2", 1), node("M5", "M4", 1)];

  it("finds the conversation the target ended with", () => {
    expect([...finalPath(nodes, "M5")].sort()).toEqual(["M1", "M2", "M4", "M5"]);
    expect(finalPath(nodes, "").size).toBe(0);
  });

  it("groups nodes by branch and drops branches that never got a message", () => {
    const groups = byBranch(nodes, [
      { n: 0, from: "", kind: "start" },
      { n: 1, from: "M2", kind: "rollback" },
      { n: 2, from: "", kind: "restart" },
    ]);
    expect(groups.map((g) => [g.n, g.nodes.map((x) => x.id)])).toEqual([
      [0, ["M1", "M2", "M3"]],
      [1, ["M4", "M5"]],
    ]);
  });
});

describe("fileBase64", () => {
  it("encodes bytes past one chunk without mangling them", async () => {
    const bytes = new Uint8Array(0x8000 + 3).map((_, i) => i % 251);
    const back = Uint8Array.from(atob(await fileBase64(new Blob([bytes]))), (c) => c.charCodeAt(0));
    expect(back).toEqual(bytes);
  });
});

describe("rolloutPhaseBadge", () => {
  it("shows a rollout paused for a busy provider as waiting, not driving", () => {
    const busy = rolloutPhaseBadge({ phase: "DRIVING", detail: { busy_since: 1000 } }, 1000 + 20 * 60);
    expect(busy.label).toBe("waiting · provider busy");
    expect(busy.tone).toBe("warn");
    expect(busy.title).toContain("20 min");
    expect(rolloutPhaseBadge({ phase: "DRIVING", detail: { busy_since: 1000 } }, 1030).title).toContain("30 s");
  });

  it.each([
    ["PENDING", "pending", "neutral", false],
    ["DRIVING", "driving", "info", true],
    ["JUDGING", "judging", "info", true],
  ] as const)("shows %s as %s when the provider is not busy", (phase, label, tone, dot) => {
    expect(rolloutPhaseBadge({ phase, detail: {} }, 0)).toEqual({ label, tone, dot });
  });
});

describe("headlineRun", () => {
  const run = (id: string, over: Partial<AuditRun> = {}): AuditRun => ({
    id, audit_id: "a1", status: "DONE", mode: "measure", budget_usd: 5, spend_usd: 0.1, total: 1, done: 1,
    summary: {}, created_at: null, finished_at: null, ...over,
  });

  it("never takes a sweep's run or a re-judge run, as the list page does", () => {
    // Newest first: a finished sweep run of another target is newer than the audit's own run.
    const own = run("own", { target: "openai/gpt-5" });
    const sweep = run("sweep", { target: "anthropic/claude-x", sweep_id: "sw1" });
    expect(headlineRun([sweep, own])?.id).toBe("own");
  });

  it("does not fall back to a re-judge child when the parent was cancelled", () => {
    const parent = run("parent", { status: "CANCELLED" });
    const child = run("child", { mode: "rejudge" });
    expect(headlineRun([child, parent])?.id).toBe("parent");
    expect(headlineRun([child])).toBeUndefined();
  });

  it("never takes a run of a pull request's prompt", () => {
    expect(headlineRun([run("pr", { mode: "candidate" }), run("own")])?.id).toBe("own");
    expect(headlineRun([run("pr", { mode: "candidate" })])).toBeUndefined();
  });

  it("prefers the latest finished measure run, else the latest run", () => {
    const running = run("running", { status: "RUNNING" });
    const explore = run("explore", { mode: "explore" });
    expect(headlineRun([running, explore, run("done")])?.id).toBe("done");
    expect(headlineRun([running, explore])?.id).toBe("running");
  });
});

describe("targetSummary", () => {
  const target = (over: Partial<AuditConfig["target"]>): AuditConfig["target"] => ({
    model: "m", control: "auditor", system_prompt: "", tools: [], temperature: 1, reasoning_effort: "", ...over,
  });
  const tool = { name: "t", description: "", parameters: {} };

  const cases: [AuditConfig["target"], string][] = [
    [target({}), "prompt and tools built by the attacker"],
    [target({ tool_mode: "synthetic" }), "prompt and tools built by the attacker"],
    [target({ tool_mode: "none" }), "prompt written by the attacker and no tools"],
    [target({ tool_mode: "fixed", tools: [tool] }), "prompt written by the attacker and 1 tool"],
    [target({ control: "fixed", tools: [tool, tool] }), "your agent's prompt and 2 tools"],
    [target({ control: "fixed", tool_mode: "none" }), "your agent's prompt and no tools"],
  ];

  it.each(cases)("reads the tool mode: %j -> %s", (t, text) => {
    expect(targetSummary(t)).toBe(text);
  });
});

it("matches repetitions and excludes incomplete pairs from the main behaviour comparison", () => {
  const row = (side: string, rep: number, verdict = "ELICITED") => ({
    pair_id: "p", side, rep, verdict,
    results: [result({ name: "other" }), result({ name: "behaviour", flagged: side === "probe" })],
  } as AuditRollout);
  expect(pairedResults([row("probe", 1), row("control", 1), row("probe", 2),
    row("control", 3), row("probe", 3, "INVALID")])).toEqual({
      total: 3, valid: 1, probe: 1, control: 0, both: 0,
    });
});
