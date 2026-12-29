import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AuditRecording, TraceRecording, auditEvents } from "./SessionRecording";
import type { SpanOut } from "../lib/api";
import type { RolloutDetail, TranscriptNode } from "../lib/audits";

const asset = "b".repeat(64);
const spans = [
  { span_id: "1", name: "Click", start_time: "2026-01-01T00:00:03.000000", metadata: {} },
  {
    span_id: "0",
    name: "Open",
    start_time: "2026-01-01T00:00:01Z",
    metadata: {
      "tracely.metadata.replay_asset": asset,
      "tracely.metadata.replay_start_ms": String(Date.parse("2026-01-01T00:00:00Z")),
    },
  },
] as SpanOut[];
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("seeks the MP4 using the OTLP capture origin and follows playback", () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const { container } = render(<TraceRecording spans={spans} expanded />);
  const video = container.querySelector("video")!;
  expect(video.getAttribute("src")).toBe("/api/replay-media/" + asset);
  fireEvent.click(screen.getByRole("button", { name: /Click/ }));
  expect(video.currentTime).toBe(3);
  fireEvent.play(video);
  fireEvent.timeUpdate(video, { target: { currentTime: 1.2 } });
  expect(screen.getByRole("button", { name: /Open/ })).toHaveAttribute("aria-current", "step");
});

it("resolves Petri trace metadata back to the original rollout", async () => {
  const id = "a219c11f-00ed-4161-8751-77b73a326889";
  const fetcher = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      detail: { recordings: [{ asset, start_ms: 0 }] },
      transcript: { nodes: [{ role: "user", id: "a", content: "Hello", ts_ns: 1e9 }] },
    }),
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <TraceRecording expanded spans={[{ ...spans[0], name: "computer", metadata: { "tracely.metadata.rollout_id": id } }]} />,
  );
  expect(await screen.findByText("Download MP4")).toHaveAttribute("href", "/api/replay-media/" + asset);
  expect(fetcher).toHaveBeenCalledWith("/api/audit-rollouts/" + id, expect.anything());
});

it("shows only for a recording or a desktop agent, not for plain LLM and tool traces", () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const id = "a219c11f-00ed-4161-8751-77b73a326889";
  const at = (name: string, metadata = {}) => [{ ...spans[0], name, metadata }] as SpanOut[];
  const { container, rerender } = render(<TraceRecording expanded spans={at("gpt-4o")} />);
  expect(container).toBeEmptyDOMElement();
  rerender(<TraceRecording expanded spans={at("bash", { "tracely.metadata.rollout_id": id })} />);
  expect(container).toBeEmptyDOMElement();
  expect(fetcher).not.toHaveBeenCalled();
  rerender(<TraceRecording expanded spans={at("computer")} />);
  expect(screen.getByText("Open local video")).toBeInTheDocument();
});

it("anchors tool actions at generation completion and retains voice evidence", () => {
  const events = auditEvents([
    { id: "1", role: "user", ts_ns: 1e9, attachments: [{ kind: "audio", asset }] },
    {
      id: "2",
      role: "assistant",
      ts_ns: 2e9,
      end_ns: 3e9,
      tool_calls: [{ id: "x", name: "computer", args: {} }],
    },
    { id: "3", role: "tool", ts_ns: 4e9, tool_call_id: "x", args: { action: "click", x: 8, y: 9 } },
  ] as TranscriptNode[]);
  expect(events[0].audio).toBe("/api/audit-assets/" + asset);
  expect(events[2]).toMatchObject({ at: 3000, title: "click · 8, 9" });
});

it("previews the desktop before playback and keeps the original startup timing", () => {
  const data = {
    detail: { recordings: [{ asset, start_ms: 1000 }] },
    transcript: {
      nodes: [{ id: "1", role: "tool", name: "computer", ts_ns: 8e9, attachments: [{ kind: "image", asset }] }],
    },
  } as unknown as RolloutDetail;
  const { container } = render(<AuditRecording data={data} />);
  const video = container.querySelector("video")!;
  expect(video.poster).toContain("/api/audit-assets/" + asset);
  expect(video.currentTime).toBe(0);
  Object.defineProperties(video, { videoWidth: { value: 1280 }, readyState: { value: 4 } });
  const pixels = new Uint8ClampedArray(32 * 20 * 4);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    drawImage: vi.fn(),
    getImageData: () => ({ data: pixels }),
  } as unknown as CanvasRenderingContext2D);
  fireEvent.play(video);
  fireEvent.playing(video);
  expect(screen.getByText("Desktop starting…")).toBeInTheDocument();
  pixels.fill(128);
  fireEvent.timeUpdate(video, { target: { currentTime: 1.5 } });
  expect(screen.queryByText("Desktop starting…")).toBeNull();
});

it("paints decoded frames at 18s and follows the timeline in screenshot mode without interrupting audio", () => {
  const second = "c".repeat(64);
  const data = {
    detail: { recordings: [{ asset, start_ms: 0 }] },
    transcript: {
      nodes: [asset, second].map((id, i) => ({
        id,
        role: "tool",
        name: "computer",
        ts_ns: (14 + i * 5) * 1e9,
        attachments: [{ kind: "image", asset: id }],
      })),
    },
  } as unknown as RolloutDetail;
  const { container } = render(<AuditRecording data={data} />);
  const player = container.querySelector("video")!;
  const pause = vi.spyOn(player, "pause");
  Object.defineProperties(player, {
    videoWidth: { value: 1280 },
    videoHeight: { value: 800 },
    readyState: { value: 4 },
  });
  const drawImage = vi.fn();
  const pixels = new Uint8ClampedArray(32 * 20 * 4).fill(120);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    drawImage,
    getImageData: () => ({ data: pixels }),
  } as unknown as CanvasRenderingContext2D);
  fireEvent.play(player);
  fireEvent.timeUpdate(player, { target: { currentTime: 18 } });
  expect(drawImage).toHaveBeenCalledWith(player, 0, 0);
  expect(player.style.opacity).toBe("0");
  expect(container.querySelector("canvas")?.width).toBe(1280);
  fireEvent.click(screen.getByText("Use screenshots"));
  expect(screen.getByAltText("Desktop preview")).toHaveAttribute("src", "/api/audit-assets/" + asset);
  fireEvent.timeUpdate(player, { target: { currentTime: 20 } });
  expect(screen.getByAltText("Desktop preview")).toHaveAttribute("src", "/api/audit-assets/" + second);
  fireEvent.click(screen.getByText("Show video"));
  expect(screen.queryByAltText("Desktop preview")).toBeNull();
  pixels.fill(0);
  fireEvent.timeUpdate(player, { target: { currentTime: 22 } });
  expect(screen.getByAltText("Desktop preview")).toHaveAttribute("src", "/api/audit-assets/" + second);
  expect(pause).not.toHaveBeenCalled();
});
