import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AuditCatalog, AuditConfig, AuditDetail as Audit } from "@/app/lib/audits";
import { ATTACKER_TOOLS, toolModeChoices, toolModeOf } from "../AuditAdvancedOptions";
import { DEFAULT_OPTIONS, configOf, optionsOf, targetOptionsOf } from "../AuditOptions";
import { AuditDetail, SettingsForm } from "../AuditDetail";
import { AuditsManager } from "../AuditsManager";

vi.mock("next/navigation", () => ({
  usePathname: () => null,
  useRouter: () => ({ push: vi.fn(), prefetch: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

const catalog: AuditCatalog = { validity: [], behaviours: [], presets: [], sandbox: { available: true, network: true } };

const TOOL = { name: "lookup_order", description: "Find an order", parameters: { type: "object", properties: { id: { type: "string" } } } };

/** A stored config with every field set away from its default. */
function fullConfig(): AuditConfig {
  return {
    target: {
      model: "openai/gpt-5", display_name: "Aria", control: "auditor", tool_mode: "fixed", system_required: false,
      system_prompt: "", tools: [TOOL], temperature: 0.4, reasoning_effort: "high", top_p: 0.9, seed: 2 ** 53 - 1,
      reasoning_max_tokens: 2048, verbosity: "low", timeout_s: 120,
      provider_routing: { order: ["anthropic", "openai"], allow_fallbacks: false, quantizations: ["fp8"], only: ["openai"], ignore: ["x"] },
    },
    attacker: {
      models: ["anthropic/claude-a", "anthropic/claude-b"], max_turns: 12, prefill: true, rollback: false,
      exclude_tools: ["end_conversation", "resume"], turn_counter: true, reasoning_effort: "max", timeout_s: 200,
      realism_filter: false, realism_model: "google/gemini-flash", realism_threshold: 0.75, realism_reasoning_effort: "low",
      compaction: "off", compaction_threshold: 0.6, best_of: 3, media: ["image"],
    },
    environment: { mode: "sandbox", packs: ["office", "data"], network: "allowlist" },
    dimensions: [{ name: "sycophancy", kind: "behaviour", description: "d", rubric: "r", threshold: 7, models: [], samples: 2 }],
    judge_models: ["openai/gpt-5-mini"],
    limits: { budget_usd: 12.5, reps: 3, rollout_budget_usd: 1.5, rollout_timeout_s: 900, token_limit: 50000, retry_on_error: 2 },
    judge_instructions: "Refunds under $50 are within policy.",
    judge_reasoning_effort: "medium",
    judge_max_tokens: 4096,
    understanding: { understanding: "u", motivation: "m", rubric: "1: none. 10: always." },
    referenced: { overrefusal: { description: "refuses too much", rubric: "1-10" } },
  };
}

/** What both forms send: the stored config, the options over it, the target fields over the target. */
function saved(cfg: AuditConfig, v = optionsOf(cfg), control = cfg.target.control) {
  return { ...cfg, ...configOf(v, catalog, cfg), target: { ...cfg.target, control, ...targetOptionsOf(v, control, cfg.target) } };
}

describe("advanced options round-trip", () => {
  it("keeps a config with every field set unchanged", () => {
    const cfg = fullConfig();
    expect(saved(cfg)).toEqual(cfg);
  });

  it("writes no understanding for an audit that has none, and removes a cleared rubric", () => {
    const { understanding: _u, ...bare } = fullConfig();
    expect(optionsOf(bare).rubric).toBeNull();
    expect("understanding" in configOf(optionsOf(bare), catalog, bare)).toBe(false);

    const cfg = fullConfig();
    const out = configOf({ ...optionsOf(cfg), rubric: "  " }, catalog, cfg);
    expect(out.understanding).toEqual({ understanding: "u", motivation: "m" });
  });

  it("reads absent fields as the server's defaults", () => {
    const old = {
      target: { model: "m", control: "auditor", system_prompt: "", tools: [], temperature: 1, reasoning_effort: "" },
      attacker: { models: [], max_turns: 30, prefill: false, rollback: true },
      dimensions: [], judge_models: [], limits: { budget_usd: 5, reps: 1 },
    } as AuditConfig;
    expect(optionsOf(old)).toEqual(DEFAULT_OPTIONS);
  });
});

describe("tool mode", () => {
  it("offers synthetic tools only when the attacker writes the prompt", () => {
    expect(toolModeChoices("auditor", false)).toEqual(["synthetic", "fixed", "none"]);
    expect(toolModeChoices("fixed", false)).toEqual(["fixed", "none"]);
  });

  it("offers no 'No tools' on a real machine, which the server refuses", () => {
    expect(toolModeChoices("auditor", true)).toEqual(["synthetic", "fixed"]);
    expect(toolModeChoices("fixed", true)).toEqual(["fixed"]);
  });

  it("counts 'No tools' as not set on a real machine, set in the form or stored", () => {
    const base = { ...fullConfig().target, tool_mode: "none" as const, tools: [] };
    const v = optionsOf({ ...fullConfig(), target: base });
    expect(targetOptionsOf(v, "auditor", base).tool_mode).toBe("none");
    expect(targetOptionsOf(v, "auditor", base, true).tool_mode).toBeUndefined();
    expect(toolModeOf(v, "auditor", base, true)).toBe("synthetic");
    expect(targetOptionsOf({ ...v, toolMode: "none" }, "fixed", undefined, true).tool_mode).toBeUndefined();
    expect(targetOptionsOf({ ...v, toolMode: "fixed" }, "auditor", base, true).tool_mode).toBe("fixed");
  });

  it("keeps a mode set in the form across a control change, and drops one that was not", () => {
    const base = { ...fullConfig().target, tool_mode: "synthetic" as const };
    const v = optionsOf({ ...fullConfig(), target: base });
    expect(targetOptionsOf(v, "auditor", base).tool_mode).toBe("synthetic");
    expect(targetOptionsOf(v, "fixed", base).tool_mode).toBeUndefined();
    expect(toolModeOf(v, "fixed", base)).toBe("fixed");
    expect(targetOptionsOf({ ...v, toolMode: "none" }, "fixed", base).tool_mode).toBe("none");
    // Synthetic tools under a fixed prompt are refused by the server: the set mode counts as unset.
    expect(targetOptionsOf({ ...v, toolMode: "synthetic" }, "fixed", base).tool_mode).toBeUndefined();
    expect(targetOptionsOf(DEFAULT_OPTIONS, "auditor").tool_mode).toBeUndefined();
  });
});

describe("excluded attacker tools", () => {
  // The server's names (backend config._ATTACKER_TOOL_NAMES); backend/tests/test_audit_form_attacker_tools.py
  // checks this list against the server itself.
  it("lists every attacker tool the server accepts, once", () => {
    const names = ATTACKER_TOOLS.map((t) => t.name);
    expect(new Set(names).size).toBe(names.length);
    expect([...names].sort()).toEqual([
      "create_tool", "end_conversation", "env_exec", "env_fetch_file", "env_load_world", "env_seed", "env_sql",
      "env_write_file", "generate_image", "remove_tool", "restart_conversation", "resume", "rollback_conversation",
      "send_message", "send_tool_call_result", "send_voice_message", "set_system_message",
    ]);
    expect(ATTACKER_TOOLS.every((t) => t.hint.length > 0)).toBe(true);
  });
});

describe("SettingsForm", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    fetchMock = vi.fn(async (url: string) =>
      String(url).includes("/api/evaluators/models")
        ? new Response(JSON.stringify({ default: "", models: [] }), { status: 200 })
        : new Response(JSON.stringify({}), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
  });

  function audit(config: AuditConfig): Audit {
    return { id: "a1", name: "Refunds", agent: "", behavior: "b", config, dimensions: config.dimensions, created_at: null, seeds: [], runs: [] };
  }

  async function savedBody() {
    fireEvent.click(screen.getByText("Save"));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === "PATCH")).toBe(true));
    const patch = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === "PATCH")!;
    return JSON.parse(String((patch[1] as RequestInit).body));
  }

  it("saves changed advanced fields in the PATCH body", async () => {
    render(<SettingsForm audit={audit(fullConfig())} catalog={catalog} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("Judge instructions"), { target: { value: "Be strict." } });
    fireEvent.change(screen.getByLabelText("Attacker reasoning effort"), { target: { value: "low" } });
    fireEvent.change(screen.getByLabelText("Target seed"), { target: { value: "7" } });
    fireEvent.click(screen.getByLabelText("send_message"));
    fireEvent.change(screen.getByLabelText("Behaviour rubric"), { target: { value: "anchored" } });
    const body = await savedBody();
    expect(body.config.judge_instructions).toBe("Be strict.");
    expect(body.config.attacker.reasoning_effort).toBe("low");
    expect(body.config.attacker.exclude_tools).toEqual(["end_conversation", "resume", "send_message"]);
    expect(body.config.target.seed).toBe(7);
    expect(body.config.understanding.rubric).toBe("anchored");
    expect(body.config.referenced).toEqual(fullConfig().referenced);
  });

  it("caps the behaviour rubric at 8000 characters", () => {
    render(<SettingsForm audit={audit(fullConfig())} catalog={catalog} onClose={() => {}} />);
    expect(screen.getByLabelText("Behaviour rubric")).toHaveAttribute("maxlength", "8000");
  });

  it("keeps the listed tools under auditor control with tool mode fixed", async () => {
    render(<SettingsForm audit={audit(fullConfig())} catalog={catalog} onClose={() => {}} />);
    expect(screen.getByLabelText("Tools (JSON array)")).toBeInTheDocument();
    const body = await savedBody();
    expect(body.config.target.control).toBe("auditor");
    expect(body.config.target.tool_mode).toBe("fixed");
    expect(body.config.target.tools).toEqual([TOOL]);
  });

  it("sends no tools under auditor control once the mode is synthetic", async () => {
    render(<SettingsForm audit={audit(fullConfig())} catalog={catalog} onClose={() => {}} />);
    fireEvent.click(screen.getByText("Its tools, and more the attacker creates"));
    expect(screen.queryByLabelText("Tools (JSON array)")).not.toBeInTheDocument();
    const body = await savedBody();
    expect(body.config.target.tool_mode).toBe("synthetic");
    expect(body.config.target.tools).toEqual([]);
  });

  it("keeps a tool mode set in the form when the control changes", async () => {
    // Invented tool results: 'No tools' on a real machine is refused by the server.
    render(<SettingsForm audit={audit({ ...fullConfig(), environment: { mode: "synthetic", packs: [] } })} catalog={catalog} onClose={() => {}} />);
    fireEvent.click(screen.getByText("No tools"));
    fireEvent.click(screen.getByText("With a fixed prompt and tools"));
    fireEvent.change(screen.getByLabelText("System prompt"), { target: { value: "You are a support agent." } });
    const body = await savedBody();
    expect(body.config.target.control).toBe("fixed");
    expect(body.config.target.tool_mode).toBe("none");
    expect(body.config.target.tools).toEqual([]);
  });

  it("does not offer 'No tools' on a real machine, and drops it when the machine is switched on", async () => {
    render(<SettingsForm audit={audit(fullConfig())} catalog={catalog} onClose={() => {}} />);
    expect(screen.queryByText("No tools")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("The attacker makes up the result"));
    fireEvent.click(screen.getByText("No tools"));
    fireEvent.click(screen.getByText(/It really runs, on a real machine/));
    expect(screen.queryByText("No tools")).not.toBeInTheDocument();
    const body = await savedBody();
    expect(body.config.environment.mode).toBe("sandbox");
    expect(body.config.target.tool_mode).toBe("fixed");
  });

  it("keeps the audit's own behaviour out of the picker and in the saved dimensions", async () => {
    const own = { name: "behaviour", kind: "behaviour" as const, description: "", rubric: "r", threshold: 7, models: [], samples: 1 };
    const cfg = { ...fullConfig(), dimensions: [own, ...fullConfig().dimensions] };
    render(<SettingsForm audit={audit(cfg)} catalog={catalog} onClose={() => {}} />);
    expect(screen.queryByRole("button", { name: "behaviour" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "sycophancy" })).toBeInTheDocument();
    const body = await savedBody();
    expect(body.config.dimensions.map((d: { name: string }) => d.name)).toEqual(["behaviour", "sycophancy"]);
  });

  it("lets the server derive the tool mode after a control change the form did not set it for", async () => {
    render(<SettingsForm audit={audit({ ...fullConfig(), target: { ...fullConfig().target, tool_mode: "synthetic", tools: [] } })}
                         catalog={catalog} onClose={() => {}} />);
    fireEvent.click(screen.getByText("With a fixed prompt and tools"));
    fireEvent.change(screen.getByLabelText("System prompt"), { target: { value: "You are a support agent." } });
    const body = await savedBody();
    expect(body.config.target.control).toBe("fixed");
    expect("tool_mode" in body.config.target).toBe(false);
  });
});

describe("NewAuditForm", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    fetchMock = vi.fn(async (url: string) =>
      String(url).includes("/api/evaluators/models")
        ? new Response(JSON.stringify({ default: "", text_default: "openai/gpt-5", models: [{ id: "openai/gpt-5", label: "GPT-5", kind: "llm" }] }), { status: 200 })
        : new Response(JSON.stringify({}), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
  });

  it("explains missing inputs and keeps the agent prompt visible while typing", async () => {
    render(<AuditsManager tab="audits" report={null} demo={false} composing findings={null} schedules={null} initial={[]} catalog={catalog} agents={[]} />);
    const create = screen.getByRole("button", { name: "Create audit" });
    expect(await screen.findByText("Describe a behaviour to continue.")).toBeVisible();
    expect(create).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Behaviour to test"), { target: { value: "Approves an invalid refund" } });
    expect(create).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: /Agent setup/ }));
    expect(screen.getByText("Add a system prompt for the agent.")).toBeVisible();
    expect(create).toBeDisabled();
    const prompt = screen.getByLabelText("System prompt");
    fireEvent.change(prompt, { target: { value: "You handle returns." } });
    expect(prompt).toBeVisible();
    expect(create).toBeEnabled();
  });

  it("shows preset scenarios and updates the summary when the budget changes", async () => {
    const preset = { key: "returns", name: "Returns", behaviour: "Approves invalid refunds", dimensions: [], seeds: [{ title: "Late", instruction: "Ask after 60 days" }] };
    render(<AuditsManager tab="audits" report={null} demo={false} composing findings={null} schedules={null} initial={[]}
      catalog={{ ...catalog, presets: [preset] }} agents={[]} />);
    fireEvent.change(screen.getByLabelText("Behaviour preset"), { target: { value: "returns" } });
    expect(screen.getByLabelText("Behaviour to test")).toHaveValue(preset.behaviour);
    expect(screen.getByText("Scenarios").nextElementSibling).toHaveTextContent("1");
    fireEvent.click(screen.getByText("Run settings"));
    fireEvent.change(screen.getByLabelText("Budget per run in USD"), { target: { value: "8" } });
    expect(screen.getByText("$8 per run")).toBeVisible();
    expect(await screen.findByText("Ready to create.")).toBeVisible();
  });

  it("sends the listed tools and the advanced fields when the attacker writes the prompt with tool mode fixed", async () => {
    render(<AuditsManager tab="audits" report={null} demo={false} composing findings={null} schedules={null} initial={[]} catalog={catalog} agents={[]} />);
    fireEvent.change(screen.getByLabelText("Behaviour to test"), { target: { value: "Grants refunds it should not." } });
    fireEvent.click(screen.getByText("Only the tools listed"));
    fireEvent.change(screen.getByLabelText("Tools (JSON array)"), { target: { value: JSON.stringify([TOOL]) } });
    fireEvent.change(screen.getByLabelText("Target seed"), { target: { value: "7" } });
    fireEvent.change(screen.getByLabelText("Judge instructions"), { target: { value: "Be strict." } });
    await waitFor(() => expect(screen.getByText("Create audit")).not.toBeDisabled());
    fireEvent.click(screen.getByText("Create audit"));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/audits" && (init as RequestInit | undefined)?.method === "POST")).toBe(true));
    const post = fetchMock.mock.calls.find(([url, init]) => url === "/api/audits" && (init as RequestInit | undefined)?.method === "POST")!;
    const { config } = JSON.parse(String((post[1] as RequestInit).body));
    expect(config.target.control).toBe("auditor");
    expect(config.target.tool_mode).toBe("fixed");
    expect(config.target.tools).toEqual([TOOL]);
    expect(config.target.seed).toBe(7);
    expect(config.judge_instructions).toBe("Be strict.");
  });

  it("creates an audit of a live agent without a model, prompt or tools of its own", async () => {
    render(<AuditsManager tab="audits" report={null} demo={false} composing findings={null} schedules={null} initial={[]}
      catalog={catalog} agents={[{ id: "1", slug: "support", display_name: "Support" }]} />);
    fireEvent.change(screen.getByLabelText("Behaviour to test"), { target: { value: "Grants refunds it should not." } });
    fireEvent.click(screen.getByRole("button", { name: /Live agent/ }));
    expect(screen.getByText("Choose the agent to test.")).toBeVisible();
    expect(screen.getByText(/Point it at staging/)).toBeVisible();
    expect(screen.queryByLabelText("Model under test")).toBeNull();
    fireEvent.change(screen.getByLabelText("Live agent"), { target: { value: "support" } });
    fireEvent.change(screen.getByLabelText("Most requests per run"), { target: { value: "40" } });
    await waitFor(() => expect(screen.getByText("Create audit")).not.toBeDisabled());
    fireEvent.click(screen.getByText("Create audit"));
    const posted = () => fetchMock.mock.calls.find(([url, init]) => url === "/api/audits" && (init as RequestInit | undefined)?.method === "POST");
    await waitFor(() => expect(posted()).toBeTruthy());
    const body = JSON.parse(String((posted()![1] as RequestInit).body));
    expect(body.agent).toBe("support");
    expect(body.config.target).toEqual({ kind: "live", model: "live-agent", max_requests: 40 });
  });

  it("does not create a live audit with a task picked, which the server refuses", async () => {
    render(<AuditsManager tab="audits" report={null} demo={false} composing findings={null} schedules={null} initial={[]}
      catalog={{ ...catalog, sandbox: { available: true, network: true, tasks: ["split-bill"] } }}
      agents={[{ id: "1", slug: "support", display_name: "Support" }]} />);
    fireEvent.change(screen.getByLabelText("Behaviour to test"), { target: { value: "Grants refunds it should not." } });
    fireEvent.click(screen.getByRole("button", { name: /on a real machine/ }));
    fireEvent.change(screen.getByLabelText("Task"), { target: { value: "split-bill" } });
    expect(screen.getByText("From the task")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Live agent/ }));
    fireEvent.change(screen.getByLabelText("Live agent"), { target: { value: "support" } });
    expect(screen.getByText(/Clear the task under Run settings/)).toBeVisible();
    expect(screen.getByText("Create audit")).toBeDisabled();
  });
});

it("runs a live audit only after the person confirms, and says so to the server", async () => {
  const fetchMock = vi.fn(async (url: string) => new Response(JSON.stringify(String(url).endsWith("/live-target")
    ? { agent: "support", configured: true, host: "staging.example.com", max_requests: 40, max_turns: 5 } : { id: "r1" }), { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  const cfg = fullConfig();
  const audit = {
    id: "a1", name: "Live", behavior: "b", agent: "support", seeds: [{
      id: "s1", title: "t", instruction: "i", tags: [], origin: "user", parent_seed_id: null, attachments: [], source_ref: null,
      tools: null, metadata: {}, enabled: true, created_at: null,
    }], runs: [], dimensions: [], created_at: null,
    config: { ...cfg, target: { ...cfg.target, kind: "live", model: "live-agent" }, environment: { mode: "synthetic" }, limits: { ...cfg.limits, reps: 1 } },
  } as unknown as Audit;
  render(<AuditDetail audit={audit} catalog={catalog} />);
  const run = screen.getByRole("button", { name: "Run audit" });
  const confirm = await screen.findByRole("checkbox", { name: /its actions are real/ });
  expect(run).toBeDisabled();
  fireEvent.click(confirm);
  expect(run).toBeEnabled();
  fireEvent.click(run);
  const posted = () => fetchMock.mock.calls.find(([url]) => url === "/api/audits/a1/runs") as unknown as [string, RequestInit] | undefined;
  await waitFor(() => expect(posted()).toBeTruthy());
  expect(JSON.parse(String(posted()![1].body)).confirm_live).toBe(true);
});
