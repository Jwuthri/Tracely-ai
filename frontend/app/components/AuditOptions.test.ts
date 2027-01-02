import { describe, expect, it } from "vitest";
import { DEFAULT_OPTIONS, configOf, optionsOf } from "./AuditOptions";
import type { AuditCatalog, AuditConfig } from "@/app/lib/audits";
import { parseTools } from "./AuditsManager";

describe("audit defaults", () => {
  // The server's defaults (backend/tracely/domain/audit/config.py): Petri's 30 turns, realism on.
  it("match the server's attacker defaults", () => {
    expect(DEFAULT_OPTIONS.maxTurns).toBe(30);
    expect(DEFAULT_OPTIONS.realism).toBe(true);
  });

  it("read a config without realism_filter as the server does: on", () => {
    const cfg = {
      target: { model: "m" }, attacker: { models: [], max_turns: 30 }, dimensions: [],
      judge_models: [], limits: { budget_usd: 5, reps: 1 },
    } as unknown as AuditConfig;
    expect(optionsOf(cfg).realism).toBe(true);
    expect(optionsOf({ ...cfg, attacker: { ...cfg.attacker, realism_filter: false } }).realism).toBe(false);
  });
});

describe("an audit on a registered task", () => {
  const catalog = { validity: [], behaviours: [], presets: [], sandbox: { available: true, tasks: ["split-bill"] } } as AuditCatalog;
  const picked = { ...DEFAULT_OPTIONS, sandbox: true, task: "split-bill", workspace: "office" as const, packs: ["office", "editor"] };

  it("sends the task's name with only the tools its image can run, and no workspace", () => {
    expect(configOf(picked, catalog).environment).toEqual({ mode: "sandbox", packs: ["dev", "editor"], task: "split-bill", network: "none" });
  });

  it("sends no task once none is picked or the machine is off", () => {
    expect(configOf({ ...picked, task: "" }, catalog).environment).not.toHaveProperty("task");
    expect(configOf({ ...picked, sandbox: false }, catalog).environment).toEqual({ mode: "synthetic" });
  });
});

describe("parseTools", () => {
  it("refuses an Anthropic-shaped tool instead of dropping its schema", () => {
    const text = JSON.stringify([{ name: "lookup", input_schema: { type: "object" } }]);
    expect(() => parseTools(text)).toThrow("use `parameters`, not `input_schema`");
  });

  it("refuses a misspelled schema key instead of dropping it", () => {
    const text = JSON.stringify([{ name: "lookup", params: { type: "object", properties: { q: { type: "string" } } } }]);
    expect(() => parseTools(text)).toThrow("Tool lookup: unknown keys params");
    const wrapped = JSON.stringify([{ type: "function", function: { name: "b", inputSchema: {} } }]);
    expect(() => parseTools(wrapped)).toThrow("Tool b: unknown keys inputSchema");
  });

  it("still accepts the flat and the OpenAI shapes", () => {
    const params = { type: "object", properties: { q: { type: "string" } } };
    const text = JSON.stringify([
      { name: "a", parameters: params },
      { type: "function", function: { name: "b", description: "B", parameters: params, strict: true } },
    ]);
    expect(parseTools(text)).toEqual([
      { name: "a", description: "", parameters: params },
      { name: "b", description: "B", parameters: params },
    ]);
  });
});
