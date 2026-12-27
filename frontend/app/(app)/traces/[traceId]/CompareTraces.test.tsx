import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { TraceDetailData } from "@/app/lib/api";
import { Comparison, compareUrl, parseTraceId } from "./CompareTraces";

vi.mock("@/app/lib/api", () => ({ getJson: vi.fn(), getTrace: vi.fn() }));

it("uses only the ID of a pasted trace link", () => {
  expect(parseTraceId("https://tracely-ai.com/traces/abc-1?view=detailed")).toBe("abc-1");
  expect(parseTraceId("  abc:1  ")).toBe("abc:1");
  for (const bad of ["..", "../admin", "/traces/%2F", "/traces/%zz", "https://x.com/api", "x?y"]) {
    expect(parseTraceId(bad)).toBe("");
  }
  expect(compareUrl("a", "b:c")).toBe("/traces/a?compare=b%3Ac");
});

it("distinguishes execution changes, unpriced usage, free calls and missing grades", () => {
  const left: TraceDetailData = {
    trace_id: "one", grade: "UNGRADED", eval_verdict: null, scores: [],
    spans: [{ name: "lookup", model_id: "first", start_time: "2026-01-01T20:00:00Z",
      end_time: "2026-01-01T20:00:01Z", type: "GENERATION", level: "DEFAULT", cost: 0,
      tokens: 40, priced: false } as TraceDetailData["spans"][0]],
  };
  const right: TraceDetailData = { ...left, trace_id: "two", grade: "ERROR",
    spans: [{...left.spans[0], model_id: "second", priced: true}] };
  render(<Comparison left={left} right={right} />);
  expect(screen.getByText("1 unpriced")).toBeVisible();
  expect(screen.getByText("$0")).toBeVisible();
  expect(screen.getByText("Ungraded")).toBeVisible();
  expect(screen.getByText("Evaluation error")).toBeVisible();
  expect(screen.getByText(/First difference at step 1/)).toBeVisible();
  expect(screen.getByText(/Swap sides/)).toHaveAttribute("href", "/traces/two?compare=one");
});
