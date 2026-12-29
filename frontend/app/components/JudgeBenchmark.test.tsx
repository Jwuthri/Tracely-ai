import { render, screen, fireEvent } from "@testing-library/react";
import { it, expect, vi, afterEach } from "vitest";
import {
  benchmark,
  demoRows,
  parseBatch,
  consensusRows,
} from "@/app/lib/judgeBenchmark";
import { demoMonitor } from "@/app/lib/judgeMonitor";
import { JudgeBenchmark } from "./JudgeBenchmark";

afterEach(() => vi.unstubAllGlobals());

it("links the fictional incident and narrows four judges to a risk", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<JudgeBenchmark demo />);
  expect(screen.getByText("INC-204")).toHaveAttribute(
    "href",
    "/reliability/replay?demo=1",
  );
  expect(screen.getByText(/200 shared/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Risk category"), {
    target: { value: "Duplicate refund" },
  });
  expect(screen.getByText(/50 shared/)).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("doesn't compare unmatched samples or invent measurements", () => {
  const rows = consensusRows(demoMonitor());
  expect(benchmark(rows, "").n).toBe(0);
  expect(benchmark(rows, "", ["Orion 1"]).n).toBe(100);
  const report = benchmark(rows.slice(0, 10), "");
  expect(report.board[0].usd).toBeNull();
  expect(report.best).toBeNull();
});

it("measures bias and rejects missing votes or nonnumeric costs", () => {
  const rows = demoRows();
  const read = () =>
    parseBatch(JSON.stringify({ schema: "tracely.judges.v1", rows }));
  const result = benchmark(read(), "");
  expect(result.board).toHaveLength(4);
  expect(result.board[0].swapped).toBeGreaterThan(0);
  expect(result.best).toBeTruthy();
  rows[0].votes.Atlas.usd = -1;
  expect(read).toThrow();
  delete rows[0].votes.Atlas;
  expect(read).toThrow();
});

it("compares a workspace reference and refreshes when the version changes", async () => {
  const request = vi
    .fn()
    .mockResolvedValue({ ok: true, json: async () => demoMonitor(true) });
  vi.stubGlobal("fetch", request);
  render(<JudgeBenchmark demo={false} />);
  fireEvent.change(await screen.findByLabelText("Reference set"), {
    target: { value: "1" },
  });
  expect(await screen.findByText(/200 shared/)).toBeVisible();
  expect(request).toHaveBeenLastCalledWith(
    "/api/judge-monitor?version=1",
    expect.anything(),
  );
});
