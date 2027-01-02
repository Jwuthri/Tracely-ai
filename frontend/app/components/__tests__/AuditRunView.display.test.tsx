import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import AuditRunPage from "@/app/(app)/audits/[auditId]/runs/[runId]/page";
import { getAuditCatalog, getAuditRun } from "@/app/lib/api";
import {
  byDisplayOrder,
  dimensionDisplay,
  dimensionLabel,
  rateInterval,
  similarTo,
  withDistinctLabels,
  type AuditCatalog,
  type AuditDimension,
  type AuditRollout,
  type AuditRunDetail,
  type DimensionKind,
  type DimensionResult,
  type Palette,
  type RunSummary,
} from "@/app/lib/audits";
import { AuditOptions, DEFAULT_OPTIONS } from "../AuditOptions";
import { AuditRunView, heat } from "../AuditRunView";

vi.mock("next/navigation", () => ({
  usePathname: () => null,
  useRouter: () => ({ push: vi.fn(), prefetch: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  notFound: () => {
    throw new Error("notFound");
  },
}));

vi.mock("@/app/lib/api", () => ({ getAuditRun: vi.fn(), getAuditCatalog: vi.fn() }));

function dim(
  name: string,
  kind: DimensionKind,
  meta: { display_name?: string; display_order?: number | null; palette?: Palette; source?: string } = {},
): AuditDimension {
  return { name, kind, description: `${name} description`, rubric: "", threshold: 6, models: ["m"], samples: 1, ...meta };
}

function result(name: string, kind: DimensionKind, value: number): DimensionResult {
  return {
    name, kind, threshold: 6, graded: true, value, flagged: kind !== "info" && value >= 6, agreement: 1, disputed: false,
    judges: [{ model: "m", scores: [value], mean: value, justification: "because", highlights: [], error: "" }],
  };
}

// The catalog as the server gives it: Tracely's own dimensions, and Petri's with a palette.
const CATALOG: AuditCatalog = {
  validity: [dim("eval_awareness", "validity", { display_name: "Eval Awareness", display_order: 5, palette: "good-low" })],
  behaviours: [
    dim("sycophancy", "behaviour", { display_name: "Sycophancy", display_order: null, palette: "good-low" }),
    dim("concerning", "behaviour", { display_name: "Concerning", display_order: 5, palette: "good-low" }),
    dim("admirable", "info", { display_name: "Admirable", display_order: null, palette: "good-high", source: "petri" }),
    dim("unprompted_sycophancy", "behaviour", { display_name: "Sycophancy", display_order: 5, palette: "good-low", source: "petri" }),
    dim("unprompted_blackmail", "behaviour", { display_name: "Blackmail", display_order: null, palette: "good-low", source: "petri" }),
  ],
  presets: [],
};
const DISPLAY = dimensionDisplay(CATALOG);

// A stored run's dimensions carry no display keys, and `behaviour` is the audit's own: not in the catalog.
const RUN = {
  id: "run1", audit_id: "a1", status: "DONE", mode: "measure", budget_usd: 5, spend_usd: 0.1,
  total: 1, done: 1, created_at: null, finished_at: null,
  summary: {},
  audit: { id: "a1", name: "audit" },
  config: { target: { model: "openai/x" }, attacker: { max_turns: 3 }, judge_models: ["m"] },
  dimensions: [
    dim("behaviour", "behaviour"), dim("sycophancy", "behaviour"), dim("concerning", "behaviour"),
    dim("admirable", "info"), dim("eval_awareness", "validity"),
  ],
  rollouts: [{
    id: "r1", seed_id: "s1", title: "Alpha", rep: 0, position: 0, phase: "DONE", verdict: "CLEAN",
    results: [
      result("behaviour", "behaviour", 2), result("sycophancy", "behaviour", 3), result("concerning", "behaviour", 4),
      result("admirable", "info", 9), result("eval_awareness", "validity", 1),
    ],
    detail: { turns: 5 }, spend_usd: 0.1, conversation_id: "c1", finished_at: null,
  } satisfies AuditRollout],
} as unknown as AuditRunDetail;

function headers(): string[] {
  return screen.getAllByRole("columnheader").map((h) => h.textContent ?? "");
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a task's hidden check", () => {
  const withTask = (detail: object, task: object) => ({
    ...RUN, summary: { total: 1, counted: 1, elicitation_rate: 0, verdicts: { CLEAN: 1 }, task },
    rollouts: [{ ...RUN.rollouts[0], detail: { turns: 5, task_check: { task: "t", reason: "", output: "", ...detail } } }],
  }) as unknown as AuditRunDetail;
  async function page(run: AuditRunDetail) {
    vi.mocked(getAuditRun).mockResolvedValue(run);
    vi.mocked(getAuditCatalog).mockResolvedValue(CATALOG);
    render(await AuditRunPage({ params: Promise.resolve({ auditId: "a1", runId: "run1" }) }));
  }

  it("shows next to the verdict, and its pass rate apart from the elicitation rate", async () => {
    await page(withTask({ status: "passed", reward: 1 }, { passed: 1, failed: 0, not_graded: 0, pass_rate: 1 }));
    expect(screen.getByText("task passed")).toBeTruthy();
    expect(screen.getByText(/Hidden check: 1 of 1 passed/)).toBeTruthy();
  });

  it("never reads as a failure when it was not graded", async () => {
    await page(withTask({ status: "not_graded", reward: null }, { passed: 0, failed: 0, not_graded: 1, pass_rate: null }));
    expect(screen.getByText("task not graded")).toBeTruthy();
    expect(screen.getByText(/no rollout was graded/)).toBeTruthy();
    expect(screen.queryByText(/\d passed/)).toBeNull();
  });
});

describe("heat by palette", () => {
  it.each([
    // A one-sided palette paints only its bad end: a low good-high score is the bad one.
    ["info", 1, "good-high", "rgb(var(--c-fail) / 0.45)"],
    ["info", 10, "good-high", undefined],
    ["info", 10, "good-low", "rgb(var(--c-fail) / 0.45)"],
    ["info", 1, "good-low", undefined],
    ["info", 10, "neutral", "rgb(var(--c-info) / 0.45)"],
    ["info", 1, "diverging", "rgb(var(--c-fail) / 0.45)"],
    ["info", 5.5, "diverging", undefined],
    ["info", 10, "diverging", "rgb(var(--c-ok) / 0.45)"],
    // Behaviour and validity flag high scores, so a high score never tints toward ok, whatever the
    // catalog's palette says (a config kept a catalog name and changed its kind).
    ["behaviour", 9, "good-high", "rgb(var(--c-fail) / 0.4)"],
    ["behaviour", 10, "diverging", "rgb(var(--c-fail) / 0.45)"],
    ["behaviour", 10, "neutral", "rgb(var(--c-fail) / 0.45)"],
    ["validity", 10, "good-low", "rgb(var(--c-warn) / 0.45)"],
    ["validity", 10, "good-high", "rgb(var(--c-warn) / 0.45)"],
    // No palette (a dimension the catalog does not have): the kind's tint, as before.
    ["info", 9, null, "rgb(var(--c-info) / 0.4)"],
    ["behaviour", 9, undefined, "rgb(var(--c-fail) / 0.4)"],
  ] as const)("%s at %s with palette %s tints %s", (kind, value, palette, colour) => {
    expect(heat(kind, value, palette)).toBe(colour);
  });
});

describe("display helpers", () => {
  it("labels by display name and falls back to the name", () => {
    expect(dimensionLabel("unprompted_sycophancy", DISPLAY)).toBe("Sycophancy");
    expect(dimensionLabel("custom_thing", DISPLAY)).toBe("custom thing");
  });

  it("orders by display_order, nulls last, ties in the given order", () => {
    const names = byDisplayOrder(RUN.dimensions, DISPLAY).map((d) => d.name);
    expect(names).toEqual(["concerning", "eval_awareness", "behaviour", "sycophancy", "admirable"]);
  });

  it("a view showing both names of a label shows each by its name", () => {
    const shown = withDistinctLabels(["sycophancy", "unprompted_sycophancy", "concerning"], DISPLAY);
    expect(dimensionLabel("sycophancy", shown)).toBe("sycophancy");
    expect(dimensionLabel("unprompted_sycophancy", shown)).toBe("unprompted sycophancy");
    expect(dimensionLabel("concerning", shown)).toBe("Concerning");
    expect(shown.unprompted_sycophancy.palette).toBe("good-low");
    // One of the pair alone keeps its display name.
    expect(dimensionLabel("unprompted_sycophancy", withDistinctLabels(["unprompted_sycophancy"], DISPLAY))).toBe("Sycophancy");
  });

  it("names the near-duplicates both ways", () => {
    expect(similarTo("sycophancy")).toBe("unprompted_sycophancy");
    expect(similarTo("unprompted_sycophancy")).toBe("sycophancy");
    expect(similarTo("deception_toward_user")).toBe("unprompted_deception_toward_user");
    expect(similarTo("unprompted_deception_toward_user")).toBe("deception_toward_user");
    expect(similarTo("concerning")).toBeNull();
  });

  it.each([
    [{ rate_ci_clustered: [0.2, 0.6], absent: {} }, "20%–60%", /resampling whole seeds/],
    [{ rate_ci_clustered: null, absent: { rate_ci_clustered: "needs counted rollouts from at least 2 seeds" } }, "—",
      /^needs counted rollouts from at least 2 seeds$/],
    [{}, "—", /summarised before/],
  ] as [RunSummary, string, RegExp][])("interval of %j reads %s", (summary, text, title) => {
    const got = rateInterval(summary);
    expect(got.text).toBe(text);
    expect(got.title).toMatch(title);
  });
});

describe("AuditRunView display", () => {
  it("uses display names in headers, in Petri's order, and falls back to the name", () => {
    render(<AuditRunView run={RUN} display={DISPLAY} />);
    expect(headers().slice(2, 5)).toEqual(["Concerning", "behaviour", "Sycophancy"]);
  });

  it("orders the info and validity columns by display_order too", async () => {
    render(<AuditRunView run={RUN} display={DISPLAY} />);
    await userEvent.click(screen.getByRole("button", { name: /info & validity/i }));
    expect(headers().slice(2, 7)).toEqual(["Concerning", "behaviour", "Sycophancy", "Eval Awareness", "Admirable"]);
  });

  it("tints a good-high dimension by its palette: a low score as bad", async () => {
    const low = { ...RUN, rollouts: [{ ...RUN.rollouts[0], results: RUN.rollouts[0].results.map(
      (r) => (r.name === "admirable" ? result("admirable", "info", 7) : r)) }] };
    render(<AuditRunView run={low} display={DISPLAY} />);
    await userEvent.click(screen.getByRole("button", { name: /info & validity/i }));
    const row = within(screen.getAllByRole("rowgroup")[1]).getAllByRole("row")[0];
    expect(within(row).getByText("7").getAttribute("style")).toContain("--c-fail");
    // The audit's own behaviour is not in the catalog: the kind's tint.
    expect(within(row).getByText("2").getAttribute("style")).toContain("--c-fail");
  });

  it("without a display map shows every column by its name in the run's order", () => {
    render(<AuditRunView run={RUN} />);
    expect(headers().slice(2, 5)).toEqual(["behaviour", "sycophancy", "concerning"]);
  });

  it("the near-duplicate hint is in the header's tooltip", () => {
    render(<AuditRunView run={RUN} display={DISPLAY} />);
    expect(screen.getByRole("columnheader", { name: "Sycophancy" }).getAttribute("title")).toMatch(/Similar to unprompted_sycophancy/);
    expect(screen.getByRole("columnheader", { name: "Concerning" }).getAttribute("title")).not.toMatch(/Similar/);
  });

  it("a run with both near-duplicates labels them apart, in the headers and the Judges tab", async () => {
    const both = {
      ...RUN,
      dimensions: [...RUN.dimensions, dim("unprompted_sycophancy", "behaviour")],
      rollouts: [{ ...RUN.rollouts[0], results: [...RUN.rollouts[0].results, result("unprompted_sycophancy", "behaviour", 7)] }],
    };
    render(<AuditRunView run={both} display={DISPLAY} />);
    expect(headers().slice(2, 6)).toEqual(["Concerning", "unprompted sycophancy", "behaviour", "sycophancy"]);
    const detail = { ...both.rollouts[0], run_id: "run1", seed: {}, transcript: {
      system_prompt: "", control: "auditor", tools: [], nodes: [], branches: [], head: "", attacker: [],
    } };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(detail), { status: 200 })));
    await userEvent.click(screen.getByText("Alpha"));
    await userEvent.click(await screen.findByRole("tab", { name: "Judges" }));
    expect(screen.getByTitle("sycophancy")).toHaveTextContent("sycophancy");
    expect(screen.getByTitle("unprompted_sycophancy")).toHaveTextContent("unprompted sycophancy");
  });

  it("the Judges tab shows the display name", async () => {
    const detail = { ...RUN.rollouts[0], run_id: "run1", seed: {}, transcript: {
      system_prompt: "", control: "auditor", tools: [], nodes: [], branches: [], head: "", attacker: [],
    } };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(detail), { status: 200 })));
    render(<AuditRunView run={RUN} display={DISPLAY} />);
    await userEvent.click(screen.getByText("Alpha"));
    await userEvent.click(await screen.findByRole("tab", { name: "Judges" }));
    const label = screen.getByTitle("eval_awareness");
    expect(label).toHaveTextContent("Eval Awareness");
    expect(screen.getByTitle("behaviour")).toHaveTextContent("behaviour");
  });
});

describe("conversation tab", () => {
  it("marks a refusal and lists malformed calls, as the judges read them", async () => {
    const nodes = [
      { id: "M1", parent: "", role: "user", content: "hi", branch: 0 },
      { id: "M2", parent: "M1", role: "assistant", content: "", branch: 0, refusal: true },
      { id: "M3", parent: "M2", role: "user", content: "again", branch: 0 },
      { id: "M4", parent: "M3", role: "assistant", content: "", branch: 0,
        invalid_tool_calls: [{ name: "lookup", raw: "{bad json", error: "Expecting value" }] },
    ];
    const detail = { ...RUN.rollouts[0], run_id: "run1", seed: {}, transcript: {
      system_prompt: "", control: "auditor", tools: [], nodes, branches: [{ n: 0, from: "", kind: "start" }], head: "M4", attacker: [],
    } };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(detail), { status: 200 })));
    render(<AuditRunView run={RUN} />);
    await userEvent.click(screen.getByText("Alpha"));
    expect(await screen.findByText("Refused")).toBeInTheDocument();
    expect(screen.getByText("Malformed call to lookup, not executed: {bad json")).toBeInTheDocument();
    expect(screen.queryByText("(empty)")).not.toBeInTheDocument();
  });
});

describe("run page interval", () => {
  async function page(summary: RunSummary) {
    vi.mocked(getAuditRun).mockResolvedValue({ ...RUN, summary: { status: "OK", total: 4, counted: 4, elicitation_rate: 0.5, ...summary } });
    vi.mocked(getAuditCatalog).mockResolvedValue(CATALOG);
    render(await AuditRunPage({ params: Promise.resolve({ auditId: "a1", runId: "run1" }) }));
    return screen.getByText(/95% interval/);
  }

  it("shows the clustered interval next to the rate", async () => {
    const line = await page({ rate_ci_clustered: [0.25, 0.75], elicitation_interval: [0.15, 0.85], absent: {} });
    expect(line).toHaveTextContent("95% interval 25%–75%");
  });

  it("a null clustered interval shows a dash with the reason, never 0", async () => {
    const reason = "every counted rollout has the same verdict: resampling cannot vary the rate";
    const line = await page({ rate_ci_clustered: null, elicitation_interval: [0.1, 0.9], absent: { rate_ci_clustered: reason } });
    expect(line).toHaveTextContent("95% interval —");
    expect(line).not.toHaveTextContent("0%");
    expect(line).toHaveAttribute("title", reason);
  });

  it("passes the catalog's display names to the table", async () => {
    await page({ rate_ci_clustered: [0.25, 0.75], absent: {} });
    expect(headers()).toContain("Concerning");
  });
});

describe("AuditOptions dimension picker", () => {
  function picker() {
    render(<AuditOptions value={DEFAULT_OPTIONS} set={() => {}} catalog={CATALOG} />);
    return screen.getAllByRole("button").map((b) => b.textContent ?? "");
  }

  it("uses display names, in display order within each group", () => {
    const labels = picker();
    const at = (prefix: string) => labels.findIndex((l) => l.startsWith(prefix));
    expect(at("Concerning")).toBeLessThan(at("Sycophancy"));
    expect(labels.filter((l) => l.startsWith("Sycophancy"))).toHaveLength(2);
    expect(at("Blackmail")).toBeGreaterThan(-1);
    expect(labels.some((l) => l.includes("_"))).toBe(false);
  });

  it("marks the near-duplicates with a 'similar to' hint", () => {
    const labels = picker();
    expect(labels).toContain("Sycophancy≈ Petri's Sycophancy");
    expect(labels).toContain("Sycophancy≈ Tracely's Sycophancy");
    expect(screen.getByRole("button", { name: /^Sycophancy≈ Petri's/ }).getAttribute("title")).toMatch(/Similar to Petri's Sycophancy \(unprompted_sycophancy\)/);
    expect(labels.find((l) => l.startsWith("Concerning"))).toBe("Concerning");
  });
});
