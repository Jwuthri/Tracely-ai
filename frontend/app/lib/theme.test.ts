import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_THEME,
  THEMES,
  THEME_INIT_SCRIPT,
  THEME_KEY,
  applyChoice,
  parseChoice,
  resolveTheme,
  storedChoice,
} from "./theme";

const painted = () => document.documentElement.dataset.theme;

/** Stand in for the OS setting. Returns a switch that flips it and tells the listeners. */
function stubScheme(prefersLight: boolean) {
  const listeners: (() => void)[] = [];
  const media = {
    matches: prefersLight,
    addEventListener: (_event: string, fn: () => void) => void listeners.push(fn),
  };
  vi.stubGlobal("matchMedia", () => media);
  return (light: boolean) => {
    media.matches = light;
    listeners.forEach((fn) => fn());
  };
}

/** Run the pre-paint script the way the browser does: as a classic script, before anything. */
const runInitScript = () => new Function(THEME_INIT_SCRIPT)();

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});
afterEach(() => vi.unstubAllGlobals());

describe("parseChoice / resolveTheme", () => {
  it("keeps every registered theme and 'system'", () => {
    for (const { name } of THEMES) expect(parseChoice(name)).toBe(name);
    expect(parseChoice("system")).toBe("system");
  });

  it("falls back to the default on anything else", () => {
    for (const junk of [null, "", "Dark", "solarized", "system ", "__proto__"]) {
      expect(parseChoice(junk)).toBe(DEFAULT_THEME);
    }
  });

  it("resolves 'system' from the OS scheme and leaves a named theme alone", () => {
    expect(resolveTheme("system", true)).toBe("light");
    expect(resolveTheme("system", false)).toBe("dark");
    expect(resolveTheme("sepia", false)).toBe("sepia");
    expect(resolveTheme("midnight", true)).toBe("midnight");
  });
});

describe("pre-paint script", () => {
  it("is self-contained: no import, no reference to this module", () => {
    expect(THEME_INIT_SCRIPT).not.toMatch(/import|require|THEMES|parseChoice|resolveTheme/);
  });

  // The script repeats parseChoice + resolveTheme in a string. This is what keeps them the same.
  it.each([...THEMES.map((t) => t.name), "system", null, "", "solarized", "Dark"])(
    "paints the same theme as resolveTheme(parseChoice(%j))",
    (stored) => {
      for (const prefersLight of [false, true]) {
        stubScheme(prefersLight);
        if (stored === null) localStorage.removeItem(THEME_KEY);
        else localStorage.setItem(THEME_KEY, stored);
        runInitScript();
        expect(painted()).toBe(resolveTheme(parseChoice(stored), prefersLight));
      }
    },
  );

  it("paints dark when nothing is stored, and when the stored value is unknown", () => {
    stubScheme(true);
    runInitScript();
    expect(painted()).toBe("dark");
    localStorage.setItem(THEME_KEY, "solarized");
    runInitScript();
    expect(painted()).toBe("dark");
  });

  it("paints dark when storage throws", () => {
    stubScheme(true);
    vi.stubGlobal("localStorage", {
      getItem: () => {
        throw new Error("denied");
      },
    });
    runInitScript();
    expect(painted()).toBe("dark");
  });

  it("follows the OS scheme live while the choice is 'system', and only then", () => {
    const flip = stubScheme(false);
    localStorage.setItem(THEME_KEY, "system");
    runInitScript();
    expect(painted()).toBe("dark");
    flip(true);
    expect(painted()).toBe("light");

    localStorage.setItem(THEME_KEY, "sepia");
    flip(false);
    expect(painted()).toBe("sepia");
  });
});

describe("applyChoice / storedChoice", () => {
  it("paints and stores a named theme", () => {
    stubScheme(true);
    applyChoice("midnight");
    expect(painted()).toBe("midnight");
    expect(localStorage.getItem(THEME_KEY)).toBe("midnight");
    expect(storedChoice()).toBe("midnight");
  });

  it("stores 'system' as the choice and paints what it resolves to", () => {
    stubScheme(true);
    applyChoice("system");
    expect(painted()).toBe("light");
    expect(storedChoice()).toBe("system");
  });

  it("still paints when storage throws, and reports the default as the stored choice", () => {
    stubScheme(false);
    const denied = () => {
      throw new Error("denied");
    };
    vi.stubGlobal("localStorage", { getItem: denied, setItem: denied });
    applyChoice("contrast");
    expect(painted()).toBe("contrast");
    expect(storedChoice()).toBe(DEFAULT_THEME);
  });
});
