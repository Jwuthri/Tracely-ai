// @vitest-environment node
import { afterEach, expect, it, vi } from "vitest";
import { authHeaders } from "@/app/lib/auth";
import { GET } from "./route";

vi.mock("@/app/lib/auth", () => ({ authHeaders: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it("only reads scoped milestones, with no key or raw count fallback", async () => {
  const headers = { Authorization: "Bearer private", "X-Tracely-Project": "p1" };
  vi.mocked(authHeaders).mockResolvedValue(headers);
  const items = [{ name: "first_trace_received", sample: true, first_at: "2026-01-01" }];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ project_id: "p1", items })));
  const response = await GET();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/onboarding\/milestones$/),
    expect.objectContaining({ headers, cache: "no-store" }));
  expect(await response.json()).toEqual({ project_id: "p1", milestones: items });
  expect(response.headers.get("cache-control")).toContain("no-store");
});

it("distinguishes expired auth and backend outages from a new workspace", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  vi.mocked(authHeaders).mockResolvedValueOnce({}).mockResolvedValueOnce({ Authorization: "Bearer private" });
  expect((await GET()).status).toBe(401);
  expect(fetch).not.toHaveBeenCalled();
  expect((await GET()).status).toBe(502);
});
