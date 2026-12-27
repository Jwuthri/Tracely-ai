import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { JudgeReliability } from "./JudgeReliability";

afterEach(() => vi.unstubAllGlobals());

it("breaks a tie, updates the scorecard and keeps all demo votes local", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<JudgeReliability demo />);
  expect(screen.getByText(/consensus · 50 examples/)).toBeVisible();
  expect(screen.getByText("-16 pp · 92% prior")).toBeVisible();
  expect(screen.getByText("Insufficient evidence")).toBeVisible();
  fireEvent.click(screen.getByText("Review next"));
  expect(screen.getByText(/supervisor_approval/)).toBeVisible();
  expect(screen.queryByText(/Atlas/)).toBeNull();
  fireEvent.click(screen.getByText("Present"));
  expect(screen.getByText(/Atlas · Present/)).toBeVisible();
  expect(screen.getByText(/consensus · 51 examples/)).toBeVisible();
  expect(screen.getByText("92.2%")).toBeVisible();
  fireEvent.click(screen.getByText("Review next"));
  fireEvent.click(screen.getByText("Present"));
  expect(screen.getByText(/1 awaiting others/)).toBeVisible();
  expect(screen.queryByText("Review next")).toBeNull();
  fireEvent.click(screen.getByText("Reset demo"));
  expect(screen.getByText(/consensus · 50 examples/)).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

const item = { id: "r", dimension: "behaviour", count: 1, mine: false, disputed: true };
const report = { queue: [item], models: [], consensus: 0 };
const sample = { audit: "Refund", behavior: "Approval", version: "v1", transcript: "Evidence" };
const response = (data: unknown, ok = true) => ({ ok, json: async () => data });

it("posts the evidence version and refreshes without offering a duplicate review", async () => {
  const request = vi
    .fn()
    .mockResolvedValueOnce(response(report))
    .mockResolvedValueOnce(response(sample))
    .mockResolvedValueOnce(response({ votes: { Atlas: true } }))
    .mockResolvedValueOnce(response({ ...report, queue: [{ ...item, mine: true }] }));
  vi.stubGlobal("fetch", request);
  render(<JudgeReliability demo={false} />);
  fireEvent.click(await screen.findByText("Review next"));
  fireEvent.click(await screen.findByText("Absent"));
  expect(await screen.findByText(/1 awaiting others/)).toBeVisible();
  expect(screen.queryByText("Review next")).toBeNull();
  expect(request.mock.calls[2][0]).toBe("/api/consensus/r/behaviour");
  expect(JSON.parse(request.mock.calls[2][1].body)).toEqual({ flagged: false, version: "v1" });
  expect(screen.getByText(/Vote saved/)).toBeVisible();
});

it("offers a refresh if a concurrent vote resolves the case", async () => {
  const request = vi
    .fn()
    .mockResolvedValueOnce(response(report))
    .mockResolvedValueOnce(response({ detail: "Consensus reached." }, false))
    .mockResolvedValueOnce(response({ ...report, queue: [] }));
  vi.stubGlobal("fetch", request);
  render(<JudgeReliability demo={false} />);
  fireEvent.click(await screen.findByText("Review next"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Consensus reached.");
  fireEvent.click(screen.getByText("Refresh"));
  expect(await screen.findByText(/0 available/)).toBeVisible();
});
