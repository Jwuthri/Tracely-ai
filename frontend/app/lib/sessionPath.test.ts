import { describe, expect, it } from "vitest";
import { sessionPath } from "./sessionPath";

describe("sessionPath", () => {
  it("keeps a decoded thread id one path segment", () => {
    expect(sessionPath("order#123", "/export")).toBe("/api/sessions/order%23123/export");
    expect(sessionPath("a/b?c=d")).toBe("/api/sessions/a%2Fb%3Fc%3Dd");
    expect(sessionPath("100% sure")).toBe("/api/sessions/100%25%20sure");
  });

  it("leaves an ordinary id as it is", () => {
    expect(sessionPath("conv-1", "/rolling-summary")).toBe("/api/sessions/conv-1/rolling-summary");
  });

  it("is what the backend gets back once the URL is parsed", () => {
    const url = new URL(`http://api${sessionPath("order#123", "/agents")}`);
    expect(url.hash).toBe("");
    expect(decodeURIComponent(url.pathname.split("/")[3])).toBe("order#123");
  });
});
