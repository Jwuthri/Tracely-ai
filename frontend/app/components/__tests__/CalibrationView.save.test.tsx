import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CalibrationView } from "../CalibrationView";

afterEach(() => vi.unstubAllGlobals());

const evaluator = { name: "faithful", kind: "llm_judge", total: 1, labeled: 0, agreement: 0, false_pass: 0, false_fail: 0 };
const row = { trace_id: "t1", session_id: "s1", observation_id: "", evaluation_level: "RUN", verdict: "PASS", human_verdict: null, input: "hi", output: "yo" };

it("says so, and stays on the run, when a label could not be saved", async () => {
  let ok = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url === "/api/annotations" ? Response.json({}, { status: ok ? 200 : 500 })
      : Response.json(url.includes("/queue") ? [row] : [evaluator])));
  // Flush the mocked queue load and its keyboard effect before the first shortcut.
  await act(async () => { render(<CalibrationView />); });
  await screen.findByText(/1 of 1/);
  await act(async () => { fireEvent.keyDown(window, { key: "f" }); });
  expect(await screen.findByRole("alert")).toHaveTextContent("wasn’t saved");
  await new Promise((r) => setTimeout(r, 500));
  expect(screen.getByText(/1 of 1/)).toBeVisible();
  ok = true;
  await act(async () => { fireEvent.keyDown(window, { key: "f" }); });
  expect(await screen.findByText(/Sample reviewed/)).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});
