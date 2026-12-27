import { afterEach, expect, it, vi } from "vitest";
import { PATCH } from "./route";

vi.mock("@/app/lib/auth", () => ({ authHeaders: async () => ({ Authorization: "Bearer signed-in" }) }));
const id = "091d0315-d4b7-4d4a-b895-7213832c5586";
const request = (project = "") => new Request("http://localhost/api/incidents/" + id, {
  method: "PATCH",
  headers: { "X-Expected-Project": project, Authorization: "Bearer untrusted" },
  body: JSON.stringify({ action: "acknowledge" }),
});

afterEach(() => vi.unstubAllGlobals());

it("requires a workspace guard and a valid incident path", async () => {
  vi.stubGlobal("fetch", vi.fn());
  expect((await PATCH(request(), { params: Promise.resolve({ id }) })).status).toBe(400);
  expect((await PATCH(request("p"), { params: Promise.resolve({ id: "../monitors" }) })).status).toBe(400);
  expect(fetch).not.toHaveBeenCalled();
});

it("sends the expected workspace alongside the signed-in identity and preserves conflicts", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "Already resolved" }, { status: 409 })));
  const result = await PATCH(request("p"), { params: Promise.resolve({ id }) });
  expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/api/incidents/" + id), expect.objectContaining({
    method: "PATCH",
    headers: expect.objectContaining({ Authorization: "Bearer signed-in", "X-Expected-Project": "p" }),
  }));
  expect(result.status).toBe(409);
  expect(await result.json()).toEqual({ detail: "Already resolved" });
});
