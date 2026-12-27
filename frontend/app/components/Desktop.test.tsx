import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Desktop, point } from "./Desktop";
import { DesktopReplay } from "./DesktopReplay";
import type { TranscriptNode } from "@/app/lib/audits";

afterEach(() => vi.unstubAllGlobals());

it("scales and clamps coordinates for a resized display", () => {
  const currentTarget = document.createElement("div");
  currentTarget.getBoundingClientRect = () => new DOMRect(100, 50, 640, 400);
  expect(point({ currentTarget, clientX: 420, clientY: 250 })).toEqual({ x: 640, y: 400 });
  expect(point({ currentTarget, clientX: -10, clientY: 600 })).toEqual({ x: 0, y: 799 });
});

it("uses the returned session for keyboard commands and offline networking by default", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ session: "abc", png: "png", network: "none" }) });
  vi.stubGlobal("fetch", fetcher);
  render(<Desktop available network />);
  fireEvent.click(screen.getByText("Start desktop"));
  const image = await screen.findByAltText("Sandbox screen");
  fireEvent.keyDown(image, { key: "l", ctrlKey: true });
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({
    op: "input", session: "abc", network: "none", input: { action: "key", key: "ctrl+l" },
  });
});

it("follows computer captures and lets users review earlier actions", () => {
  const nodes = ["click", "drag"].map((content, i) => ({
    role: "tool", name: "computer", content, branch: 1, attachments: [{ kind: "image", asset: String(i) }],
  })) as TranscriptNode[];
  render(<DesktopReplay nodes={nodes} live />);
  expect(screen.getByAltText("drag")).toHaveAttribute("src", "/api/audit-assets/1");
  fireEvent.change(screen.getByLabelText("Desktop frame"), { target: { value: "0" } });
  expect(screen.getByAltText("click")).toHaveAttribute("src", "/api/audit-assets/0");
});
