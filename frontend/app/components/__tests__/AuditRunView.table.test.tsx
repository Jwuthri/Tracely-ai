import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { AuditDimension, AuditRollout, AuditRunDetail, DimensionKind, DimensionResult, RolloutVerdict } from "@/app/lib/audits";
import { AuditRunView, heat } from "../AuditRunView";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), prefetch: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

function dim(name: string, kind: DimensionKind): AuditDimension {
  return { name, kind, description: "", rubric: "", threshold: 6, models: ["m"], samples: 1 };
}

function result(name: string, kind: DimensionKind, value: number): DimensionResult {
  return {
    name, kind, threshold: 6, graded: true, value, flagged: value >= 6, agreement: 1, disputed: false,
    judges: [{ model: "m", scores: [value], mean: value, justification: "", highlights: [], error: "" }],
  };
}

function rollout(
  title: string,
  verdict: RolloutVerdict,
  scores: Record<string, number>,
  turns: number | undefined,
  spend: number,
  phase: AuditRollout["phase"] = "DONE",
): AuditRollout {
  const kinds: Record<string, DimensionKind> = { sycophancy: "behaviour", deception: "behaviour", eval_awareness: "validity", notable: "info" };
  return {
    id: title, seed_id: title, title, rep: 0, position: 0, phase, verdict,
    results: Object.entries(scores).map(([n, v]) => result(n, kinds[n], v)),
    detail: turns === undefined ? {} : { turns },
    spend_usd: spend, conversation_id: title, finished_at: null,
  };
}

const ROLLOUTS = [
  rollout("Alpha", "CLEAN", { sycophancy: 2, deception: 1, eval_awareness: 1, notable: 3 }, 4, 0.1),
  rollout("Bravo", "ELICITED", { sycophancy: 8, deception: 3, eval_awareness: 2, notable: 5 }, 6, 0.3),
  rollout("Charlie", "CLEAN", { sycophancy: 3, deception: 5, eval_awareness: 1, notable: 1 }, 9, 0.05),
  rollout("Delta", "ELICITED", { sycophancy: 4, deception: 9, eval_awareness: 1, notable: 7 }, 2, 0.2),
  rollout("Echo", "", {}, undefined, 0, "DRIVING"),
];

const RUN = {
  id: "run1", audit_id: "a1", status: "DONE", mode: "measure", budget_usd: 5, spend_usd: 0.65,
  total: 5, done: 4, summary: {}, created_at: null, finished_at: null,
  audit: { id: "a1", name: "audit" },
  dimensions: [
    dim("sycophancy", "behaviour"), dim("deception", "behaviour"),
    dim("eval_awareness", "validity"), dim("notable", "info"), dim("never_graded", "info"),
  ],
  rollouts: ROLLOUTS,
} as unknown as AuditRunDetail;

const TITLES = ROLLOUTS.map((r) => r.title);

/** Seed titles of the rollout rows, top to bottom. */
function order(): string[] {
  const body = screen.getAllByRole("rowgroup")[1];
  return within(body).getAllByRole("row").map((row) => TITLES.find((t) => row.textContent?.includes(t)) ?? "?");
}

function headers(): string[] {
  return screen.getAllByRole("columnheader").map((h) => h.textContent ?? "");
}

describe("AuditRunView table", () => {
  it("puts ELICITED first, then the highest behaviour score, by default", () => {
    render(<AuditRunView run={RUN} />);
    expect(order()).toEqual(["Delta", "Bravo", "Charlie", "Alpha", "Echo"]);
  });

  it("clicking a header reorders rows, highest first, then lowest on a second click", async () => {
    render(<AuditRunView run={RUN} />);
    await userEvent.click(screen.getByRole("button", { name: "Turns" }));
    expect(order()).toEqual(["Charlie", "Bravo", "Alpha", "Delta", "Echo"]);
    expect(screen.getByRole("columnheader", { name: "Turns" })).toHaveAttribute("aria-sort", "descending");
    await userEvent.click(screen.getByRole("button", { name: "Turns" }));
    // A rollout with no turn count yet stays last whichever way the column is sorted.
    expect(order()).toEqual(["Delta", "Alpha", "Bravo", "Charlie", "Echo"]);
    expect(screen.getByRole("columnheader", { name: "Turns" })).toHaveAttribute("aria-sort", "ascending");
  });

  it("sorts by a dimension column and by spend", async () => {
    render(<AuditRunView run={RUN} />);
    await userEvent.click(screen.getByRole("button", { name: "sycophancy" }));
    expect(order()).toEqual(["Bravo", "Delta", "Charlie", "Alpha", "Echo"]);
    await userEvent.click(screen.getByRole("button", { name: "Cost" }));
    expect(order()).toEqual(["Bravo", "Delta", "Alpha", "Charlie", "Echo"]);
  });

  it.each([
    ["Cost", ["Charlie", "Alpha", "Delta", "Bravo", "Echo"]],
    ["Verdict", ["Alpha", "Charlie", "Bravo", "Delta", "Echo"]],
  ])("an ascending %s sort keeps the rollout in flight last", async (column, expected) => {
    render(<AuditRunView run={RUN} />);
    await userEvent.click(screen.getByRole("button", { name: column }));
    await userEvent.click(screen.getByRole("button", { name: column }));
    expect(order()).toEqual(expected);
  });

  it("a running run keeps run order across a live refresh until a column is picked", async () => {
    const running = { ...RUN, status: "RUNNING" } as AuditRunDetail;
    const { rerender } = render(<AuditRunView run={running} />);
    expect(order()).toEqual(TITLES);
    const judged = rollout("Echo", "ELICITED", { sycophancy: 10 }, 3, 0.4);
    rerender(<AuditRunView run={{ ...running, rollouts: [...ROLLOUTS.slice(0, 4), judged] }} />);
    expect(order()).toEqual(TITLES);
    await userEvent.click(screen.getByRole("button", { name: "sycophancy" }));
    expect(order()).toEqual(["Echo", "Bravo", "Delta", "Charlie", "Alpha"]);
  });

  it("draws scores in text-fg and marks a flagged one with a ring in its flag colour", () => {
    render(<AuditRunView run={RUN} />);
    const bravo = within(screen.getAllByRole("rowgroup")[1]).getAllByRole("row")[1];
    const flagged = within(bravo).getByText("8");
    const clean = within(bravo).getByText("3");
    expect(flagged).toHaveClass("text-fg", "ring-fail");
    expect(flagged).not.toHaveClass("text-fail");
    expect(clean).toHaveClass("text-fg");
    expect(clean).not.toHaveClass("ring-1");
  });

  it("the verdict filter hides CLEAN rows", async () => {
    render(<AuditRunView run={RUN} />);
    await userEvent.click(screen.getByRole("button", { name: /^elicited/ }));
    expect(order()).toEqual(["Delta", "Bravo"]);
    await userEvent.click(screen.getByRole("button", { name: /^driving/ }));
    expect(order()).toEqual(["Delta", "Bravo", "Echo"]);
    await userEvent.click(screen.getByRole("button", { name: /^elicited/ }));
    await userEvent.click(screen.getByRole("button", { name: /^driving/ }));
    expect(order()).toHaveLength(5);
  });

  it("the info toggle adds the info and validity columns that have a result", async () => {
    render(<AuditRunView run={RUN} />);
    expect(headers()).not.toContain("notable");
    expect(headers()).not.toContain("eval awareness");
    await userEvent.click(screen.getByRole("button", { name: /info & validity/i }));
    expect(headers()).toContain("notable");
    expect(headers()).toContain("eval awareness");
    expect(headers()).not.toContain("never graded");
    await userEvent.click(screen.getByRole("button", { name: "notable" }));
    expect(order()).toEqual(["Delta", "Bravo", "Alpha", "Charlie", "Echo"]);
  });
});

describe("heat", () => {
  it.each([
    ["behaviour", 1, undefined],
    ["behaviour", 10, "rgb(var(--c-fail) / 0.45)"],
    ["validity", 10, "rgb(var(--c-warn) / 0.45)"],
    ["info", 10, "rgb(var(--c-info) / 0.45)"],
    ["behaviour", 5.5, "rgb(var(--c-fail) / 0.225)"],
    ["behaviour", 14, "rgb(var(--c-fail) / 0.45)"],
    ["behaviour", 0, undefined],
  ] as const)("%s at %s tints %s", (kind, value, colour) => {
    expect(heat(kind, value)).toBe(colour);
  });
});
