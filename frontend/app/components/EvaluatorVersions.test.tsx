import { afterEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { EvaluatorVersions } from "./EvaluatorVersions";

const current = {
  id: "judge", revision: 2, name: "Useful", description: "", kind: "llm_judge" as const,
  score_name: "useful", level: "AGENT_RUN" as const, enabled: true,
  config: { prompt: "New", threshold: 0.7, model: "second" },
};
const previous = { ...current, revision: 1, config: { prompt: "Old", threshold: 0.5, model: "first" } };
const history = () => Response.json({ current: 2, versions: [current, previous] });
const open = () => fireEvent.click(screen.getByText("Version history · v2"));

afterEach(() => { vi.unstubAllGlobals(); });

it("shows changed settings and a combined estimate before running the saved pair", async () => {
  const sample = { sample: "q", grades: 2, models: ["first", "second"], estimated_usd: 0.002,
    rows: [{ trace_id: "t" }] };
  const cell = { value: 0.6, output: "", verdict: "PASS", comment: "" };
  const fetch = vi.fn().mockResolvedValueOnce(history()).mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({
      ...sample, rows: [{ trace_id: "t", before: cell, after: { ...cell, verdict: "FAIL" } }],
    }));
  vi.stubGlobal("fetch", fetch);
  render(<EvaluatorVersions evaluator={current} onRestored={vi.fn()} />);
  expect(fetch).not.toHaveBeenCalled();
  open();
  expect(await screen.findByText("Old")).toBeVisible();
  expect(screen.getByText("New")).toBeVisible();
  expect(screen.getByText("threshold")).toBeVisible();
  expect(screen.getByText("model")).toBeVisible();
  expect(screen.queryByText("Run both versions")).toBeNull();
  fireEvent.click(screen.getByText("Preview & estimate"));
  expect(await screen.findByText(/Estimated cost for both versions/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ versions: [1, 2], evaluator_id: "judge", config: {} });
  fireEvent.click(screen.getByText("Run both versions"));
  expect(await screen.findByText("New failure")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toMatchObject({ versions: [1, 2], sample: "q", trace_ids: ["t"] });
});

it("requires confirmation and passes the expected revision to restore", async () => {
  const restored = { ...previous, revision: 3 };
  const fetch = vi.fn().mockResolvedValueOnce(history()).mockResolvedValueOnce(Response.json(restored));
  vi.stubGlobal("fetch", fetch);
  const onRestored = vi.fn();
  render(<EvaluatorVersions evaluator={current} onRestored={onRestored} />);
  open();
  fireEvent.click(await screen.findByText("Restore v1"));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Confirm restore"));
  await waitFor(() => expect(onRestored).toHaveBeenCalledWith(restored));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ expected_revision: 2, restore_revision: 1 });
});

it("blocks stale editors from restoring over newer changes", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(history()));
  render(<EvaluatorVersions evaluator={{ ...current, revision: 1 }} onRestored={vi.fn()} />);
  fireEvent.click(screen.getByText("Version history · v1"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Reload");
  expect(screen.queryByText("Restore v1")).toBeNull();
});
