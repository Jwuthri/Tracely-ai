import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ExperimentList, RunActions } from "./ExperimentTools";
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("watches visible runs, filters by version and stops refreshing on unmount", () => {
  vi.useFakeTimers();
  const { unmount } = render(
    <ExperimentList
      runs={[
        {
          id: "id",
          kind: "audit",
          name: "Test refunds",
          done: 4,
          total: 6,
          status: "RUNNING",
          created_at: null,
        },
        {
          id: "r",
          kind: "python",
          name: "Test local",
          done: 2,
          total: 2,
          status: "DONE",
          config: { version: "v23" },
          created_at: null,
        },
      ]}
    />
  );
  expect(screen.getByRole("link", { name: /Test refunds/ })).toHaveAttribute("href", "/experiments/audit/id");
  fireEvent.change(screen.getByLabelText("Search experiments"), { target: { value: "v23" } });
  expect(screen.queryByText("Test refunds")).toBeNull();
  expect(screen.getByText("Test local")).toBeVisible();
  act(() => vi.advanceTimersByTime(3000));
  expect(refresh).toHaveBeenCalledTimes(1);
  unmount();
  act(() => vi.advanceTimersByTime(3000));
  expect(refresh).toHaveBeenCalledTimes(1);
});
it("copies a runnable watcher without automatically launching paid work", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<RunActions id="r" kind="audit" canRerun />);
  fireEvent.click(screen.getByRole("button"));
  expect(await screen.findByText("copied")).toBeVisible();
  expect(writeText.mock.calls[0][0]).toContain('client.run("r", kind="audit")');
  expect(writeText.mock.calls[0][0]).toContain("# repeat = client.audits.rerun");
});
