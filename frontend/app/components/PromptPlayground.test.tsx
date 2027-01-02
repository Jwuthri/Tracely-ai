import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { PromptPlayground } from "./PromptPlayground";

const sent: { path: string; body: any }[] = [];
let replies: Record<string, { status?: number; body: unknown }>;
beforeEach(() => {
  vi.useFakeTimers();
  sent.length = 0;
  replies = { "/api/prompt-playground/estimate": { body: { cells: 1, estimated_usd: 0.02, problem: "" } } };
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    sent.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const { status = 200, body } = replies[path];
    return new Response(JSON.stringify(body), { status });
  });
});
const settle = () => act(() => vi.advanceTimersByTimeAsync(700));
const mount = () =>
  render(
    <PromptPlayground columns={[]} run={null} notice="" prompts={[]} datasets={[]}
      models={[{ id: "openai/x", label: "X" }]} defaultModel="openai/x" />
  );

it("prices the grid before it can run, and again after an edit", async () => {
  mount();
  const run = () => screen.getByRole("button", { name: "Run" });
  expect(run()).toBeDisabled();
  await settle();
  expect(screen.getByText(/1 call, at most \$0.02/)).toBeInTheDocument();
  expect(run()).toBeEnabled();
  fireEvent.change(screen.getByLabelText("input"), { target: { value: "hi" } });
  expect(run()).toBeDisabled();
  await settle();
  expect(sent.at(-1)!.body.rows).toEqual([{ input: "hi" }]);
  expect(run()).toBeEnabled();
});

it("says what is missing when the workspace has no model key", async () => {
  replies["/api/prompt-playground/estimate"].body = {
    cells: 1, estimated_usd: 0.02, problem: "No key. Add one in Settings → API keys.",
  };
  mount();
  await settle();
  expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();
  expect(screen.getByRole("link", { name: /Add a key/ })).toHaveAttribute("href", "/settings/api-keys");
});

it("saves a column as a new prompt and then offers the next version", async () => {
  replies["/api/prompts"] = { body: { name: "support", version: 1, created: true } };
  mount();
  fireEvent.change(screen.getByLabelText("Prompt name"), { target: { value: "support" } });
  fireEvent.click(screen.getByRole("button", { name: "Save as v1" }));
  await settle();
  expect(sent.find((s) => s.path === "/api/prompts")!.body).toMatchObject({ name: "support", base_version: 0, model: "openai/x" });
  expect(screen.getByRole("button", { name: "Save as v2" })).toBeInTheDocument();
});

it("shows a finished run's outputs and their cost", async () => {
  render(
    <PromptPlayground
      columns={[]} notice="" prompts={[]} datasets={[]} models={[]} defaultModel=""
      run={{
        id: "r", status: "DONE", error: null, total: 2, budget_usd: 1, spend_usd: 0.5, experiments: ["a", "b"],
        variants: [
          { messages: [], model: "m1", settings: {}, tools: [], prompt_name: "support", prompt_version: 2 },
          { messages: [], model: "m2", settings: {}, tools: [] },
        ],
        rows: [{ input: "q", expected: "yes" }] as never, dataset: { name: "d", version: 1 }, check: "exact",
        cells: [
          { position: 0, output: "yes", latency_ms: 10, input_tokens: 1, output_tokens: 1, cost_usd: 0.5, passed: true },
          { position: 1, error: "rate limited" },
        ],
      }}
    />
  );
  expect(screen.getByText("support v2")).toBeInTheDocument();
  expect(screen.getByText(/^Passed/)).toBeInTheDocument();
  expect(screen.getByText("rate limited")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Compare experiments/ })).toHaveAttribute(
    "href", "/experiments/python/b?tab=compare&baseline=a"
  );
  await settle();
});
