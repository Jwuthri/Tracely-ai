import { describe, expect, it } from "vitest";
import { clusterHref, clusterQuery, compactCount, rankClusters, sortHref, type ClusterEvidence } from "./clusterPriority";

const sample: ClusterEvidence = {
  id: "a", label: "Timeout", agent: "orders", taxonomy: "tool error", count: 40,
  status: "OPEN", severity: "low", last_seen_at: "2026-05-01T00:00:00Z",
};
const clusters = [
  sample,
  { ...sample, id: "b", count: 60, status: "PROMOTED", severity: "" },
  { ...sample, id: "c", count: 6, agent: "billing", severity: " HIGH " },
  { ...sample, id: "d", count: 4, agent: "billing", severity: "medium", status: "IGNORED" },
  { ...sample, id: "e", count: 3, agent: null, severity: "unexpected" },
];
const order = (sort: string, dir = "desc") =>
  rankClusters(clusters, clusterQuery({ sort, dir })).map((c) => c.id);

describe("failure cluster priority", () => {
  it("retains frequency ordering by default and validates URL options", () => {
    expect(order("unknown")).toEqual(["b", "a", "c", "d", "e"]);
    expect(order("frequency", "asc")).toEqual(["e", "d", "c", "a", "b"]);
    expect(clusterQuery({ min_size: "1", sort: "bad", dir: "no" })).toEqual({
      sort: "frequency", direction: "desc", openOnly: false, minSize: undefined,
    });
  });

  it("uses only known analysis levels and keeps unrated clusters last in either direction", () => {
    expect(order("severity")).toEqual(["c", "d", "a", "b", "e"]);
    expect(order("severity", "asc")).toEqual(["a", "d", "c", "b", "e"]);
  });

  it("computes agent share before hiding promoted and ignored issues and never pools missing agents", () => {
    const rows = rankClusters(clusters, clusterQuery({ sort: "impact", status: "open" }));
    expect(rows.map((c) => [c.id, c.impact, c.agentTotal])).toEqual([
      ["c", 0.6, 10], ["a", 0.4, 100], ["e", null, 0],
    ]);
    expect(order("impact", "asc")).toEqual(["a", "d", "b", "c", "e"]);
  });

  it("breaks ties by recency then ID without mutating the original list", () => {
    const input = [{ ...sample, id: "z" }, { ...sample, id: "b", last_seen_at: null }, sample];
    expect(rankClusters(input, clusterQuery({})).map((c) => c.id)).toEqual(["a", "z", "b"]);
    expect(input[0].id).toBe("z");
  });

  it("keeps filters and resets the page when sorting", () => {
    const q = clusterQuery({ sort: "impact", min_size: "8", status: "open" });
    expect(clusterHref(q, 3)).toBe("/clusters?sort=impact&dir=desc&min_size=8&status=open&page=3");
    expect(sortHref(q, "impact")).toBe("/clusters?sort=impact&dir=asc&min_size=8&status=open");
    expect(sortHref(q, "severity")).toBe("/clusters?sort=severity&dir=desc&min_size=8&status=open");
  });
});

it("compacts counts to at most 4 characters", () => {
  for (const n of [9, 999, 1000, 12345, 999999, 4200000]) {
    expect(compactCount(n).length).toBeLessThanOrEqual(4);
  }
  expect(compactCount(1000)).toBe("1K");
  expect(compactCount(12345)).toBe("12K");
  expect(compactCount(999)).toBe("999"); // exact below 1k
});
