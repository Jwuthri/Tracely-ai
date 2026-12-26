import { afterEach, expect, it, vi } from "vitest";
import { PUT } from "./route";

vi.mock("@/app/lib/auth", () => ({
  authHeaders: async () => ({ Authorization: "Bearer server", "X-Tracely-Project": "project" }),
}));
afterEach(() => vi.unstubAllGlobals());

it("guards the budget update and forwards only the server credentials", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ budget_cents: 100 }))
    .mockResolvedValueOnce(new Response("sensitive", { status: 409 }));
  vi.stubGlobal("fetch", fetch);
  const request = () => new Request("https://example.org/?path=forged", {
    method: "PUT",
    headers: { Authorization: "Bearer forged", "X-Tracely-Project": "forged", "X-Expected-Project": "expected" },
    body: JSON.stringify({ budget_cents: 100, extra: "ignored" }),
  });
  expect((await PUT(new Request("https://example.org/"))).status).toBe(400);
  expect(fetch).not.toHaveBeenCalled();
  const res = await PUT(request());
  expect(fetch.mock.calls[0][0]).toMatch(/\/api\/trends\/costs\/budget$/);
  expect(fetch.mock.calls[0][1]).toMatchObject({
    headers: { Authorization: "Bearer server", "X-Tracely-Project": "project", "X-Expected-Project": "expected" },
    method: "PUT", body: '{"budget_cents":100}',
  });
  expect(res.headers.get("cache-control")).toContain("no-store");
  const conflict = await PUT(request());
  expect(conflict.status).toBe(409);
  expect(await conflict.text()).toBe("");
});
