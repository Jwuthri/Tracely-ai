import { describe, expect, it } from "vitest";

import { forwardedProject, orgChanged } from "./scope";

describe("forwardedProject", () => {
  it("forwards the saved workspace unchanged outside Clerk mode", () => {
    expect(forwardedProject("local", "ws1", undefined, undefined)).toBe("ws1");
    expect(forwardedProject("dev", "ws1", "org_a", "org_b")).toBe("ws1");
  });

  it("sends nothing when no workspace was picked", () => {
    expect(forwardedProject("clerk", undefined, "org_a", "org_a")).toBeNull();
    expect(forwardedProject("local", "", undefined, undefined)).toBeNull();
  });

  it("forwards a Clerk choice only under the org it was picked in", () => {
    expect(forwardedProject("clerk", "ws1", "org_a", "org_a")).toBe("ws1");
    // switched to org_b (or removed from org_a): the backend would 403 every request
    expect(forwardedProject("clerk", "ws1", "org_a", "org_b")).toBeNull();
    expect(forwardedProject("clerk", "ws1", "org_a", null)).toBeNull();
  });

  it("treats a personal Clerk session as the empty org", () => {
    expect(forwardedProject("clerk", "ws1", "", null)).toBe("ws1");
    expect(forwardedProject("clerk", "ws1", "", "org_a")).toBeNull();
  });

  it("drops a Clerk choice saved before the org was recorded", () => {
    expect(forwardedProject("clerk", "ws1", undefined, "org_a")).toBeNull();
    expect(forwardedProject("clerk", "ws1", undefined, null)).toBeNull();
  });
});

describe("orgChanged", () => {
  it("is true only when the active Clerk org moved", () => {
    expect(orgChanged("org_a", "org_a")).toBe(false);
    expect(orgChanged(null, null)).toBe(false);
    expect(orgChanged("org_a", "org_b")).toBe(true);
    expect(orgChanged("org_a", null)).toBe(true);
    expect(orgChanged(null, "org_a")).toBe(true);
  });
});
