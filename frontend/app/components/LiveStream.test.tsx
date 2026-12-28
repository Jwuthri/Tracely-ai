import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LiveStream } from "./LiveStream";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("waits for a cold rollout, appends audio/video in order, seeks to live and cleans up", async () => {
  vi.useFakeTimers();
  const appended: number[] = [];
  class Buffer extends EventTarget {
    buffered = { length: 1, start: () => 18, end: () => 19 };
    appendBuffer(bytes: Uint8Array) {
      appended.push(bytes[0]);
      this.dispatchEvent(new Event("updateend"));
    }
  }
  class Source extends EventTarget {
    static isTypeSupported = () => true;
    addSourceBuffer() {
      return new Buffer();
    }
  }
  vi.stubGlobal("MediaSource", Source);
  vi.spyOn(URL, "createObjectURL").mockImplementation((source) => {
    Promise.resolve().then(() => (source as EventTarget).dispatchEvent(new Event("sourceopen")));
    return "blob:live";
  });
  const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  let calls = 0;
  const fetcher = vi.fn(async (_url: string, _options: RequestInit) => ({
    ok: true,
    json: async () =>
      ++calls <= 9
        ? { error: "Starting" }
        : { generation: "a", sequence: calls, init: "AQ==", segment: calls === 10 ? "Ag==" : "Aw==" },
  }));
  vi.stubGlobal("fetch", fetcher);
  const fallback = vi.fn();
  const { unmount } = render(<LiveStream rollout="roll" onFallback={fallback} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(6750);
  });
  expect(fallback).not.toHaveBeenCalled();
  expect(appended).toEqual([1, 2, 3]);
  expect(JSON.parse(String(fetcher.mock.calls[10][1].body))).toEqual({
    op: "stream",
    rollout: "roll",
    generation: "a",
    after: 10,
  });
  const player = screen.getByLabelText("Live sandbox desktop") as HTMLVideoElement;
  expect(player.currentTime).toBe(18);
  fireEvent.playing(player);
  fireEvent.click(screen.getByText("Unmute"));
  expect(player.muted).toBe(false);
  unmount();
  expect(revoke).toHaveBeenCalledWith("blob:live");
  expect(fetcher.mock.calls[10][1].signal?.aborted).toBe(true);
});
