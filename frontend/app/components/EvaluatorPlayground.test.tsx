import { afterEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { EvaluatorPlayground } from "./EvaluatorPlayground";

const draft = () => ({ prompt: "Test" });
const props = { level: "AGENT_RUN" as const, kind: "llm_judge", evaluatorId: "e", draft };
const cell = { value: 0.9, output: "", verdict: "PASS", comment: "Good" };
const rows = ["trace1", "trace2"].map(trace_id => ({ trace_id, before: cell }));
const sample = { sample: "quote", rows, grades: 2, models: ["test/model"], estimated_usd: .001 };
const preview = () => fireEvent.click(screen.getByRole("button", { name: "Preview & estimate" }));

afterEach(() => { vi.unstubAllGlobals(); });

it("requires a separate run after estimating and explains reversals without assuming a human label", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({
      ...sample, rows: rows.map((row, i) => ({
        ...row, human: i === 1 ? "PASS" : null,
        after: { ...cell, verdict: "FAIL", value: 0.2, comment: "Incomplete" },
      })),
    }));
  vi.stubGlobal("fetch", fetch);
  render(<EvaluatorPlayground {...props} />);
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.queryByText("Run draft")).toBeNull();
  preview();
  expect(await screen.findByText(/Estimated cost/)).toHaveTextContent("$0.001000");
  expect(screen.getByText(/test\/model/)).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ kind: "llm_judge", level: "AGENT_RUN",
    evaluator_id: "e", limit: 3, config: draft() });
  fireEvent.click(screen.getByRole("button", { name: "Run draft" }));
  expect(await screen.findByText("New failure")).toBeVisible();
  expect(screen.getByText("False positive vs your label")).toBeVisible();
  expect(screen.getByText(/2 failed/)).toBeVisible();
  expect(screen.queryByText("Run draft")).toBeNull();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ sample: "quote", trace_ids: ["trace1", "trace2"] });
  expect(screen.getByText("Trace 1 ↗")).toHaveAttribute("href", "/traces/trace1");
});

it("keeps unknown pricing visible and invalidates the sample when the count changes", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({ ...sample, estimated_usd: null })));
  render(<EvaluatorPlayground {...props} />);
  preview();
  expect(await screen.findByText(/Price unavailable/)).toBeVisible();
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "1" } });
  expect(screen.queryByText("Run draft")).toBeNull();
});

it("requires a fresh estimate when the sample has changed", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({ detail: "Sample changed." }, { status: 409 })));
  render(<EvaluatorPlayground {...props} />);
  preview();
  fireEvent.click(await screen.findByText("Run draft"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Sample changed.");
  expect(screen.queryByText("Run draft")).toBeNull();
});

it("never sends an invalid draft", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<EvaluatorPlayground {...props} draft={() => { throw new Error("Invalid rubric"); }} />);
  preview();
  expect(await screen.findByRole("alert")).toHaveTextContent("Invalid rubric");
  expect(fetch).not.toHaveBeenCalled();
});
