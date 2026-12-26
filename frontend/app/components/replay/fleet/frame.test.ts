import { describe, expect, it } from "vitest";
import { studioLayout } from "./frame";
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
