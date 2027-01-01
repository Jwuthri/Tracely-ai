import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RecordingReview } from "./RecordingReview";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
afterEach(() => {
  vi.unstubAllGlobals();
  refresh.mockClear();
});

const preview = {
  confirmation: "reviewed", previous_available: true, judges: ["refund policy"],
  changes: [
    { kind: "tools", position: 1, before: null, after: "check_order", fields: [] },
    { kind: "llm", position: 1, before: "model", after: "model", fields: ["output"] },
  ],
};

it("previews, cancels without saving and confirms only the reviewed version", async () => {
  const request = vi.fn().mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(Response.json(preview)).mockResolvedValueOnce(Response.json({ verdict: "PASS", case_version: 3 }));
  vi.stubGlobal("fetch", request);
  render(<RecordingReview caseId="case" traceId="fixed" version={2} />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Preview recording changes"));
  expect(await screen.findByText("Add check_order")).toBeVisible();
  expect(screen.getByText("Update model · output")).toBeVisible();
  expect(screen.getByText(/incur charges/)).toBeVisible();
  fireEvent.click(screen.getByText("Cancel"));
  expect(request).toHaveBeenCalledTimes(1);
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({ trace_id: "fixed", case_version: 2 });
  fireEvent.click(screen.getByText("Preview recording changes"));
  fireEvent.click(await screen.findByText("Verify and save recording"));
  expect(await screen.findByText(/Replay v3/)).toBeVisible();
  expect(request.mock.calls[2][0]).toBe("/api/cases/case/recording");
  expect(JSON.parse(request.mock.calls[2][1].body)).toEqual({ trace_id: "fixed", case_version: 2, confirmation: "reviewed" });
  expect(refresh).toHaveBeenCalledOnce();
});

it("discards a stale preview instead of retrying the write", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(Response.json({detail:"Case changed"}, { status:409 })));
  render(<RecordingReview caseId="case" traceId="x" version={1} />);
  fireEvent.click(screen.getByText("Preview recording changes"));
  fireEvent.click(await screen.findByText("Verify and save recording"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Case changed");
  expect(screen.queryByText("Verify and save recording")).toBeNull();
  expect(refresh).not.toHaveBeenCalled();
});
