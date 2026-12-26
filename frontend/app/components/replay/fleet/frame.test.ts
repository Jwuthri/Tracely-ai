import { describe, expect, it } from "vitest";
import { bubbleSide, speakerAt, studioLayout, type StudioPose } from "./frame";
import type { Bubble } from "../office";
import type { ReplayActor } from "../timeline";

const agent = (id: string, parent = ""): ReplayActor => ({
  id, name: id, kind: parent ? "subagent" : "agent", parent, depth: parent ? 1 : 0,
  first_ms: 0, last_ms: 0, events: 1, errors: 0,
});

describe("3D office seating", () => {
  it("centers a solo desk without assigning the customer a workstation", () => {
    const layout = studioLayout([{ ...agent("guest"), kind: "customer" }, agent("root")]);
    expect(layout.desks).toEqual({ root: { x: 50, y: 56 } });
  });

  it.each([7, 15, 25, 40])("gives mixed teams of %i separate workstations", size => {
    const staff = Array.from({ length: size }, (_, i) => agent(String(i), i < 6 ? "" : "0"));
    const { desks, deskScale } = studioLayout(staff);
    const points = Object.values(desks);
    expect(points).toHaveLength(staff.length);
    for (const [i, a] of points.entries()) {
      expect(a.y + deskScale * 11).toBeLessThan(102);
      for (const b of points.slice(i + 1)) {
        expect(Math.abs(a.x - b.x) >= 14 * deskScale || Math.abs(a.y - b.y) >= 17 * deskScale).toBe(true);
      }
    }
  });
});

describe("3D office speech bubbles", () => {
  const pose = (bubble: Bubble | null): StudioPose => ({
    x: 50, y: 50, at: "desk", action: null, working: false, entered: true, facing: 1, phone: "idle", bubble,
  });

  it("tracks the narrated character through a handoff and a backwards seek", () => {
    const poses = new Map([
      ["first", pose({ type: "speech", text: "☎ Check the order" })],
      ["second", pose({ type: "thought", text: "Looking it up" })],
    ]);
    expect(speakerAt(poses, "first", false)).toBe("first");
    expect(speakerAt(poses, "second", false)).toBe("second");
    expect(speakerAt(poses, "first", false)).toBe("first");
  });

  it("keeps a final response readable but skips stale lines, tool results and errors during replay", () => {
    const poses = new Map([
      ["answer", pose({ type: "speech", text: "Delivery on Friday", faded: true })],
      ["tool", pose({ type: "chip", icon: "tool", text: "find_order" })],
      ["error", pose({ type: "error", text: "Not found" })],
      ["silent", pose(null)],
    ]);
    for (const id of poses.keys()) expect(speakerAt(poses, id, false)).toBeUndefined();
    expect(speakerAt(poses, "answer", true)).toBe("answer");
    expect(speakerAt(poses, undefined, true)).toBeUndefined();
  });

  it("moves the bubble toward the open side when there is too little headroom", () => {
    expect(bubbleSide(720, 190, 880)).toBe("above");
    expect(bubbleSide(720, 80, 880)).toBe("left");
    expect(bubbleSide(70, 95, 360)).toBe("right");
    expect(bubbleSide(180, 120, 360)).toBe("above");
  });
});
