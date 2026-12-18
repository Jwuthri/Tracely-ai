import { describe, expect, it } from "vitest";
import {
  defaultMode,
  hrefWithView,
  MODE_KEY,
  PIN_DEFAULT_SCRIPT,
  paramFromView,
  resolveView,
  storedMode,
  usedBefore,
  viewFromParam,
} from "@/app/lib/traceViewMode";

/** A browser's localStorage, as far as this module reads it. */
const store = (items: Record<string, string> = {}) => ({ getItem: (k: string) => items[k] ?? null });

describe("trace view ⇄ URL", () => {
  it("round-trips the three views a link can name", () => {
    for (const p of ["conversation", "detailed", "timeline"]) {
      expect(paramFromView(viewFromParam(p)!)).toBe(p);
    }
    expect(viewFromParam("timeline")).toEqual({ mode: "detailed", tab: "timeline" });
    expect(viewFromParam("table")).toEqual({ mode: "detailed", tab: "table" });
  });

  it("reads an unknown or missing value as no choice", () => {
    expect(viewFromParam("chat")).toBeNull();
    expect(viewFromParam("")).toBeNull();
    expect(viewFromParam(undefined)).toBeNull();
  });

  it("sets ?view= and keeps the rest of the address", () => {
    const chat = { mode: "conversation", tab: "table" } as const;
    expect(hrefWithView("/traces/t1", chat)).toBe("/traces/t1?view=conversation");
    expect(hrefWithView("/sessions/s1?view=timeline&x=1#turn", chat)).toBe("/sessions/s1?view=conversation&x=1#turn");
    expect(hrefWithView("/traces/t1", { mode: "detailed", tab: "timeline" })).toBe("/traces/t1?view=timeline");
  });
});

describe("which view opens", () => {
  it("lets the URL win over the stored choice", () => {
    const s = store({ [MODE_KEY]: "conversation" });
    expect(resolveView("detailed", s)).toEqual({ view: { mode: "detailed", tab: "table" }, source: "url" });
    expect(resolveView("timeline", s).view).toEqual({ mode: "detailed", tab: "timeline" });
  });

  it("falls back to the stored choice, then to the default", () => {
    expect(resolveView(undefined, store({ [MODE_KEY]: "conversation" }))).toEqual({
      view: { mode: "conversation", tab: "table" },
      source: "stored",
    });
    expect(resolveView("nonsense", store({ [MODE_KEY]: "detailed" })).source).toBe("stored");
    expect(resolveView(undefined, store()).source).toBe("default");
  });

  it("ignores a stored value it does not know", () => {
    expect(storedMode(store({ [MODE_KEY]: "spreadsheet" }))).toBeNull();
    expect(storedMode(null)).toBeNull();
  });
});

describe("the default, when nothing was chosen", () => {
  it("is the conversation view for a new browser", () => {
    expect(defaultMode(store())).toBe("conversation");
    expect(defaultMode(store({ "tracely-theme": "light" }))).toBe("conversation"); // a theme is not use of the app
  });

  it("stays detailed for a browser that used Tracely before", () => {
    expect(usedBefore(store({ tracely_quest_v1: JSON.stringify({ visited: ["trends"] }) }))).toBe(true);
    expect(usedBefore(store({ "tracely.traceTable.prefs": '{"hidden":[]}' }))).toBe(true);
    expect(usedBefore(store({ "tracely.traceView.wide": "0" }))).toBe(true);
    expect(defaultMode(store({ "tracely.traceTable.prefs": "{}" }))).toBe("detailed");
  });

  it("does not throw on blocked storage", () => {
    const blocked = { getItem: () => { throw new Error("SecurityError"); } };
    expect(defaultMode(blocked)).toBe("conversation");
    expect(storedMode(blocked)).toBeNull();
  });
});

describe("pinning the default on the first page load", () => {
  /** Run the root layout's inline script against a fake localStorage. */
  function firstLoad(items: Record<string, string>) {
    const storage = {
      getItem: (k: string) => items[k] ?? null,
      setItem: (k: string, v: string) => void (items[k] = v),
    };
    new Function("localStorage", PIN_DEFAULT_SCRIPT)(storage);
    return items[MODE_KEY];
  }

  it("pins conversation in a browser with no trace of the app", () => {
    expect(firstLoad({})).toBe("conversation");
  });

  it("pins detailed where the app was used before", () => {
    expect(firstLoad({ tracely_quest_v1: "{}" })).toBe("detailed");
    expect(firstLoad({ "tracely.traceTable.prefs": '{"hidden":[]}' })).toBe("detailed");
  });

  it("stays pinned once the app has written its own items", () => {
    // the bug this guards: the trace list's table writes its prefs on mount, so deciding any
    // later than the first load reads every new browser as an old one
    const items: Record<string, string> = {};
    expect(firstLoad(items)).toBe("conversation");
    items["tracely.traceTable.prefs"] = '{"hidden":[]}';
    items.tracely_quest_v1 = JSON.stringify({ visited: ["trace"] });
    expect(firstLoad(items)).toBe("conversation");
    expect(resolveView(undefined, { getItem: (k) => items[k] ?? null }).view.mode).toBe("conversation");
  });

  it("never replaces a choice, and survives blocked storage", () => {
    expect(firstLoad({ [MODE_KEY]: "detailed" })).toBe("detailed");
    const blocked = { getItem: () => { throw new Error("SecurityError"); }, setItem: () => {} };
    new Function("localStorage", PIN_DEFAULT_SCRIPT)(blocked); // must not throw
  });
});
