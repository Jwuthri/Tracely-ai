import { afterEach, expect, it, vi } from "vitest";
import { GET, PUT } from "./route";
import { POST } from "./check/route";

vi.mock("@/app/lib/auth", () => ({
  authHeaders: async () => ({ Authorization: "Bearer private", "X-Tracely-Project": "actual" }),
}));

afterEach(() => vi.unstubAllGlobals());

function request(method: string) {
  return new Request("https://app.example/api/project/ingestion?url=ignored", {
    method,
    headers: {
      Authorization: "Bearer ignored",
      "X-Tracely-Project": "ignored",
      "X-Expected-Project": "expected",
    },
    body: method === "GET" ? undefined : JSON.stringify({ warning_minutes: 15 }),
  });
}

it("only uses server credentials and a fixed target and sends no caller payload on checks", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({ status: "verified" }));
  vi.stubGlobal("fetch", fetch);
  const response = await POST(request("POST"));
  expect(fetch.mock.calls[0][0]).toMatch(/\/api\/project\/ingestion\/check$/);
  expect(fetch.mock.calls[0][1]).toMatchObject({
    headers: {
      Authorization: "Bearer private",
      "X-Tracely-Project": "actual",
      "X-Expected-Project": "expected",
    },
    method: "POST",
    body: undefined,
    cache: "no-store",
  });
  expect(await response.json()).toEqual({ status: "verified" });
  expect(response.headers.get("cache-control")).toContain("no-store");
});

it("rejects requests without a project assertion and strips upstream failure bodies", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(new Response("private", { status: 409 }))
    .mockRejectedValueOnce(new Error("private"));
  vi.stubGlobal("fetch", fetch);
  expect((await POST(new Request("https://app.example"))).status).toBe(400);
  expect(fetch).not.toHaveBeenCalled();
  const conflict = await PUT(request("PUT"));
  expect(conflict.status).toBe(409);
  expect(await conflict.text()).toBe("");
  expect(fetch.mock.calls[0][1].body).toEqual('{"warning_minutes":15}');
  const unavailable = await GET(request("GET"));
  expect(unavailable.status).toBe(502);
  expect(await unavailable.text()).toBe("");
});
