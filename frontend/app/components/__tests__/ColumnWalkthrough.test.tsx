import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EvaluatorsManager } from "../EvaluatorsManager";
import { createEvaluator, generateEvaluator, listJudgeModels } from "../../lib/evaluators";

vi.mock("@/app/lib/evaluators", async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  listEvaluators: vi.fn(async () => []),
  listTemplates: vi.fn(async () => []),
  listJudgeModels: vi.fn(async () => ({ models: [], default: "" })),
  generateEvaluator: vi.fn(async () => ({
    name: "Refund accuracy", kind: "llm_judge", level: "AGENT_RUN",
    config: { prompt: "Grade the refund.", output_type: "score" },
  })),
  createEvaluator: vi.fn(async body => ({ ...body, id: "ev1" })),
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ configured: true })));
});
afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

function open(mode: string) {
  window.history.replaceState(null, "", "/evaluators?new=1&mode=" + mode);
  render(<EvaluatorsManager />);
}
const button = (name: string) => screen.getByRole("button", { name });
const next = () => fireEvent.click(button("Next"));
function highlighted(target: string) {
  expect(document.querySelector(`[data-column-guide="${target}"]`)).toHaveClass("ring-signal");
}

it("walks the actual form, checks inputs and waits for an explicit save", async () => {
  open("guide");
  await screen.findByText("Manual");
  highlighted("manual");
  fireEvent.click(screen.getByText("Manual"));
  highlighted("level");
  next();
  highlighted("name");
  expect(button("Next")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Metric Name"), { target: { value: "Refund accuracy" } });
  next();
  highlighted("prompt");
  expect(button("Next")).toBeDisabled();
  fireEvent.change(screen.getByPlaceholderText(/You are evaluating/), { target: { value: "Grade the refund." } });
  next();
  highlighted("save");
  expect(createEvaluator).not.toHaveBeenCalled();
  fireEvent.click(button("Create Column"));
  await screen.findByText(/Created “Refund accuracy”/);
  expect(createEvaluator).toHaveBeenCalledTimes(1);
  expect(window.location.search).toBe("");
  expect(screen.getByRole("link", { name: /View scores/ })).toHaveAttribute("href", "/traces");
});

it("follows template navigation and lets someone exit without losing their decision draft", async () => {
  vi.mocked(listJudgeModels).mockResolvedValueOnce({
    default: "typesafe/jev", models: [{ id: "typesafe/jev", kind: "decision", label: "Jev" }],
  });
  open("guide");
  fireEvent.click(await screen.findByText("Browse Library"));
  highlighted("templates");
  fireEvent.click(await screen.findByText(/Back/));
  fireEvent.click(screen.getByText("Manual"));
  await screen.findByText("Question Type");
  next();
  fireEvent.change(screen.getByLabelText("Metric Name"), { target: { value: "Task done" } });
  next();
  highlighted("decision");
  fireEvent.click(button("Previous"));
  highlighted("name");
  fireEvent.click(button("Exit guide"));
  expect(screen.queryByRole("region", { name: "Column walkthrough" })).toBeNull();
  expect(screen.getByLabelText("Metric Name")).toHaveValue("Task done");
  expect(createEvaluator).not.toHaveBeenCalled();
});

it("opens the AI description, generates a reviewable draft and never auto-saves", async () => {
  open("ai");
  const input = await screen.findByLabelText("Describe your metric");
  expect(generateEvaluator).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "Check refunds" } });
  fireEvent.click(button("Generate"));
  await waitFor(() => expect(generateEvaluator).toHaveBeenCalledWith("Check refunds"));
  expect(await screen.findByLabelText("Metric Name")).toHaveValue("Refund accuracy");
  expect(createEvaluator).not.toHaveBeenCalled();
  expect(button("Create Column")).toBeEnabled();
});
