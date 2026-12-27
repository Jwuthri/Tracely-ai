import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { range } from "./range";
import { DateRange } from "./DateRange";

const clock = Date.parse("2026-04-05T12:00:00Z");

it("includes an entire single UTC day in both the plot and the API filter", () => {
  const result = range({ start: "2026-03-29", end: "2026-03-29" }, clock)!;
  expect(result.dates).toEqual(["2026-03-29"]);
  expect(result.days).toBe(1);
  expect(Object.fromEntries(new URLSearchParams(result.bounds))).toEqual({
    start: "2026-03-29T00:00:00.000Z", end: "2026-03-30T00:00:00.000Z",
  });
});

it("keeps the original UTC cut-off for both rolling and custom shared charts", () => {
  const asof = "2026-04-03T09:00:00.000Z";
  const fixed = range({ days: "7", asof }, clock)!;
  expect(fixed.dates).toHaveLength(8);
  expect(fixed.now).toBe(asof);
  expect(new URLSearchParams(fixed.bounds).get("start")).toBe("2026-03-27T09:00:00.000Z");
  const partial = range({ start: "2026-04-01", end: "2026-04-03", asof }, clock)!;
  expect(partial.now).toBe(asof);
  expect(partial.dates).toHaveLength(3);
});

it("rejects impossible, reversed, future and oversized windows", () => {
  for (const [start, end] of [["2026-02-29", "2026-03-01"], ["2026-02-02", "2026-02-01"],
    ["2026-01-01", "2026-04-01"], ["2026-04-05", "2026-04-06"]]) {
    expect(range({ start, end }, clock)).toBeNull();
  }
  expect(range({ start: "2026-01-01", end: "2026-03-31" }, clock)?.days).toBe(90);
  expect(range({ asof: "bad" }, clock)).toBeNull();
});

it("labels both boundaries and caps them at the current UTC date", () => {
  render(<DateRange view="Costs" start="2026-03-01" end="2026-03-03" today="2026-04-05" fixed />);
  expect(screen.getByLabelText("From")).toHaveValue("2026-03-01");
  expect(screen.getByLabelText("Through")).toHaveAttribute("max", "2026-04-05");
});
