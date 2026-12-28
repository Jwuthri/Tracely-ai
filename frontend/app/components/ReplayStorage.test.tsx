import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayStorage } from "./ReplayStorage";

const data = {
  retention_days: null, bytes: 2048, recordings: 1024, assets: 1024, frames: 0,
  videos: [], audits: [{ id: "audit", name: "Studio", bytes: 1024, recordings: [] }],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("reports usage and only submits an expiry policy after confirmation", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => data });
  vi.stubGlobal("fetch", fetcher);
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(<ReplayStorage admin />);
  expect(await screen.findByText("2 KiB")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Media retention"), { target: { value: "30" } });
  fireEvent.click(screen.getByText("Save retention"));
  expect(confirm).toHaveBeenCalled();
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Save retention"));
  await waitFor(() => expect(screen.getByText("Retention saved.")).toBeInTheDocument());
  expect(fetcher).toHaveBeenLastCalledWith("/api/project/replay-storage", expect.objectContaining({
    method: "PUT", body: '{"days":30}',
  }));
});

it("leaves retention read-only for members", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => data }));
  render(<ReplayStorage admin={false} />);
  expect(await screen.findByLabelText("Media retention")).toBeDisabled();
  expect(screen.queryByText("Save retention")).toBeNull();
});
