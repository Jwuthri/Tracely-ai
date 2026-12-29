import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { demoMonitor, trend } from "@/app/lib/judgeMonitor";
import { JudgeMonitor } from "./JudgeMonitor";

afterEach(() => vi.unstubAllGlobals());

it("compares only joint examples, flags drops and freezes local demo sets without a request", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<JudgeMonitor demo />);
  expect(screen.getByText("-18 pp")).toBeVisible();
  expect(screen.getByText("Review before release")).toBeVisible();
  expect(screen.getByText("76% vs 96%")).toBeVisible();
  expect(screen.getByText(/Orion 2 entered the sample.*Orion 1 left the sample/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Behaviour"), { target: { value: "authorization" } });
  expect(screen.getByText("-30 pp")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Compare with"), { target: { value: "Orion 1" } });
  expect(screen.getByText(/No shared examples/)).toBeVisible();
  fireEvent.click(screen.getByText("Save reference set"));
  expect(screen.getByLabelText("Reference set")).toHaveValue("2");
  fireEvent.change(screen.getByLabelText("Reference set"), { target: { value: "1" } });
  expect(screen.getByText("No drift alerts")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Agreement floor"), { target: { value: "95" } });
  expect(screen.getAllByText("Below floor")).toHaveLength(2);
  expect(request).not.toHaveBeenCalled();
});

it("uses a digest to save and surfaces stale snapshots without switching to a saved version", async () => {
  const data = demoMonitor();
  data.groups[0].panel = { Atlas: true };
  const response = (obj: unknown, ok = true) => ({ ok, json: async () => obj });
  const request = vi
    .fn()
    .mockResolvedValue(response(data))
    .mockResolvedValueOnce(response(data))
    .mockResolvedValueOnce(response({ detail: "Sample changed." }, false));
  vi.stubGlobal("fetch", request);
  render(<JudgeMonitor demo={false} />);
  expect(await screen.findByText(/49 shared examples/)).toBeVisible();
  fireEvent.click(screen.getByText("Save reference set"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Sample changed.");
  expect(request).toHaveBeenNthCalledWith(
    2,
    "/api/judge-monitor",
    expect.objectContaining({ method: "POST", body: JSON.stringify({ digest: data.digest }) }),
  );
  expect(screen.getByLabelText("Reference set")).toHaveValue("0");
});

it("requires enough examples and class coverage to report a stable judge", () => {
  const g = demoMonitor().groups[4];
  const group = { ...g, n: 10 };
  expect(trend([g], "Atlas", 90).status).toBe("Limited");
  expect(trend([group], "Atlas", 90).status).toBe("One class");
  expect(trend([group, { ...group, truth: false, panel: { Atlas: false } }], "Atlas", 90).status).toBe(
    "No baseline",
  );
});
