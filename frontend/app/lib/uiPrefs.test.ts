import { describe, expect, it } from "vitest";
import { saveUiPref, withPref } from "./uiPrefs";

type Call = { method: string; body?: unknown };

function fakeFetch(get: { ok: boolean; body?: unknown } | "throws", putOk = true) {
  const calls: Call[] = [];
  const impl = (async (_url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (method === "GET") {
      if (get === "throws") throw new Error("network down");
      return { ok: get.ok, json: async () => get.body } as Response;
    }
    return { ok: putOk, json: async () => ({}) } as Response;
  }) as typeof fetch;
  return { impl, calls };
}

describe("withPref", () => {
  it("sets one key and keeps the others", () => {
    expect(withPref({ hiddenTypes: ["TOOL"], other: 1 }, "voice", { provider: "openai" })).toEqual({
      hiddenTypes: ["TOOL"],
      other: 1,
      voice: { provider: "openai" },
    });
  });
});

describe("saveUiPref", () => {
  it("merges into what the server holds now", async () => {
    const { impl, calls } = fakeFetch({ ok: true, body: { prefs: { hiddenTypes: ["TOOL"] } } });
    expect(await saveUiPref("voice", { provider: "grok", voice: "ara" }, impl)).toBe(true);
    expect(calls.map((c) => c.method)).toEqual(["GET", "PUT"]);
    expect(calls[1].body).toEqual({
      prefs: { hiddenTypes: ["TOOL"], voice: { provider: "grok", voice: "ara" } },
    });
  });

  it("writes nothing when the current prefs cannot be read", async () => {
    for (const get of [{ ok: false, body: {} }, "throws" as const, { ok: true, body: {} }]) {
      const { impl, calls } = fakeFetch(get);
      expect(await saveUiPref("voice", { provider: "grok" }, impl)).toBe(false);
      expect(calls.map((c) => c.method)).toEqual(["GET"]);
    }
  });

  it("reports a refused write", async () => {
    const { impl } = fakeFetch({ ok: true, body: { prefs: {} } }, false);
    expect(await saveUiPref("hiddenTypes", [], impl)).toBe(false);
  });
});
