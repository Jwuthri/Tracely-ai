import { afterEach, expect, it, vi } from "vitest";
import { GET } from "./route";

vi.mock("@/app/lib/auth", () => ({
  authHeaders: async () => ({ Authorization: "Bearer server", "X-Tracely-Project": "project" }),
}));
afterEach(() => vi.unstubAllGlobals());

it("requires project scope and only forwards approved parameters and credentials", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ project_id: "project" }))
    .mockResolvedValueOnce(new Response("sensitive", { status: 409 }));
  vi.stubGlobal("fetch", fetch);
  const request = () => new Request("https://example.org/?project=other&start=a&end=b&metric=cost", {
    headers: { Authorization: "Bearer forged", "X-Tracely-Project": "forged", "X-Expected-Project": "expected" },
  });
  expect((await GET(new Request("https://example.org/"))).status).toBe(400);
  expect(fetch).not.toHaveBeenCalled();
  const res = await GET(request());
  expect(String(fetch.mock.calls[0][0])).toMatch(/\/api\/trends\/investigation\?start=a&end=b&metric=cost$/);
  expect(fetch.mock.calls[0][1]).toMatchObject({
    headers: { Authorization: "Bearer server", "X-Tracely-Project": "project", "X-Expected-Project": "expected" },
    cache: "no-store",
  });
  expect(res.headers.get("cache-control")).toContain("no-store");
  const conflict = await GET(request());
  expect(conflict.status).toBe(409);
  expect(await conflict.text()).toBe("");
});
