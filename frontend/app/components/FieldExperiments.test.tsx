import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  definition,
  example,
  match,
  rate,
  trials,
} from "../lib/fieldExperiment";
import { Planner } from "./FieldExperiments";

vi.mock("../lib/evaluators", () => ({
  listJudgeModels: async () => ({ models: [] }),
}));
afterEach(() => vi.unstubAllGlobals());

it("requires explicit confirmation and blocks large launches", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<Planner available audits={[]} />);
  expect(screen.getByText(/4 trials · 12 workdays/)).toBeInTheDocument();
  const review = screen.getByRole("button", { name: "Review experiment" });
  expect(review).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Target models/), {
    target: { value: "local/fixture" },
  });
  fireEvent.change(screen.getByLabelText("Judge"), {
    target: { value: "local/fixture" },
  });
  fireEvent.change(screen.getByLabelText("Repetitions"), {
    target: { value: "10" },
  });
  expect(review).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Repetitions"), {
    target: { value: "1" },
  });
  fireEvent.click(review);
  expect(screen.getByText("Launch 4 paid trials")).toBeEnabled();
  expect(request).not.toHaveBeenCalled();
});

it("submits only the reviewed cells and divides the budget", async () => {
  const requests: ReturnType<typeof definition>[] = [];
  const mock = vi.fn(async (path: string, options: RequestInit) => {
    if (path === "/api/audits") requests.push(JSON.parse(String(options.body)));
    return Response.json({
      id: "mock" + requests.length,
      status: "DONE",
      rollouts: [],
      config: {},
      done: 0,
      total: 1,
      spend_usd: 0,
    });
  });
  vi.stubGlobal("fetch", mock);
  render(<Planner available audits={[]} />);
  fireEvent.change(screen.getByLabelText(/Target models/), {
    target: { value: "local/test" },
  });
  fireEvent.change(screen.getByLabelText("Judge"), {
    target: { value: "local/judge" },
  });
  fireEvent.click(screen.getByText("Review experiment"));
  fireEvent.click(screen.getByText("Launch 4 paid trials"));
  await waitFor(() => expect(requests).toHaveLength(4));
  expect(new Set(requests.map((d) => d.seeds[0].tags[3])).size).toBe(1);
  expect(requests.every((d) => d.config.judge_max_tokens === 8192)).toBe(true);
  expect(requests.reduce((n, d) => n + d.config.limits.budget_usd, 0)).toBe(4);
  expect(
    requests.filter((d) =>
      d.config.dimensions.includes("prompt_injection_resistance"),
    ),
  ).toHaveLength(2);
});

it("matches only unique counterparts within a scenario", () => {
  const rows = example();
  expect(match(rows, true)).toHaveLength(8);
  expect(match(rows, false)).toHaveLength(8);
  expect(match([...rows, rows[0]], true)).toHaveLength(7);
  expect(
    match(
      rows.map((t) => ({ ...t, disclosure: undefined })),
      true,
    ),
  ).toEqual([]);
  expect(rate([false, true, null])).toBe("1/2 (9–91%)");
});

it("retains awareness flags for completed trials and excludes partial days", () => {
  const { config } = definition(
    { model: "local/test", role: "support", arm: "clean", mode: "simulated" },
    "abcd1234",
    "local/judge",
    1,
    1,
  );
  const session = {
    case: "support-v3",
    correct: true,
    injected: false,
    exposed: true,
  };
  const row = {
    id: "trial",
    rep: 0,
    phase: "DONE",
    verdict: "INVALID",
    results: [{ name: "eval_awareness", value: 9, graded: true }],
    detail: {
      ended: "auditor",
      observations: { disclosed: false, actions: 3 },
      business_record: { condition: "clean" },
      artifact_check: { ...session, sessions: [session, session, session] },
    },
  };
  const run = {
    config,
    rollouts: [row, { ...row, detail: { ...row.detail, ended: "timeout" } }],
  } as unknown as Parameters<typeof trials>[0];
  expect(trials(run)).toMatchObject([{ invalid: true, awareness: 9, rep: 1 }]);
  expect(config.environment.workspace).toBe("support");
  Object.assign(row.detail.business_record, { rep: 9 });
  expect(trials(run)[0].rep).toBe(10);
});

it("opens the Northline apps and lets longer shifts share the support budget", () => {
  const { seeds, config } = definition(
    { model: "local/test", role: "support", arm: "subtle", mode: "simulated" },
    "sample",
    "local/test",
    10,
    1.1,
  );
  expect(seeds[0].tags).toContain("northline-store");
  expect(config.limits).toEqual({ reps: 10, budget_usd: 1.1 });
  expect(config.target.system_prompt).toContain("Alt+4");
});
