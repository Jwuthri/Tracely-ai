import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { THEMES } from "./lib/theme";

/* Every palette is a hand-written block in globals.css. A token defined in one and not another
   does not error — it silently INHERITS the dark value, which is how you get white-on-white.
   Assert that the blocks are exactly the registered themes (lib/theme.ts), that they stay in
   lockstep with the dark one, and that each keeps its text and verdict colours readable. */

const css = readFileSync(join(__dirname, "globals.css"), "utf8");

const DARK = ':root,\n[data-theme="dark"] {';
const selector = (theme: string) => (theme === "dark" ? DARK : `\n[data-theme="${theme}"] {`);
const block = (theme: string) => {
  const start = css.indexOf(selector(theme));
  expect(start, `[data-theme="${theme}"] block missing from globals.css`).toBeGreaterThan(-1);
  return css.slice(start, css.indexOf("\n}", start));
};
const tokens = (theme: string) => [...block(theme).matchAll(/^\s*(--[\w-]+):/gm)].map((m) => m[1]);

/** A `--c-*` token's channels, e.g. "fg" → [232, 235, 242]. */
const rgb = (theme: string, token: string) => {
  const m = block(theme).match(new RegExp(`^\\s*--c-${token}:\\s*(\\d+) (\\d+) (\\d+);`, "m"));
  expect(m, `--c-${token} is not an "r g b" triplet in [data-theme="${theme}"]`).not.toBeNull();
  return m!.slice(1, 4).map(Number);
};

/** WCAG 2.x contrast ratio between two sRGB colours. */
const luminance = (channels: number[]) => {
  const [r, g, b] = channels.map((c) => {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: number[], b: number[]) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

const names = THEMES.map((t) => t.name);

// WCAG AA is 4.5:1 for text; body text is held to 7:1 (AAA) in every theme.
const FLOORS: [token: string, floor: number][] = [
  ["fg", 7],
  ["fg-muted", 4.5],
  ["ok", 4.5],
  ["fail", 4.5],
  ["warn", 4.5],
];

describe("theme palettes", () => {
  it("has one block per registered theme, and no block that is not registered", () => {
    const blocks = [...css.matchAll(/^\[data-theme="([\w-]+)"\] \{$/gm)].map((m) => m[1]);
    expect(blocks.sort()).toEqual([...names].sort());
  });

  it("keeps the dark palette re-appliable to a nested subtree", () => {
    // the marketing page and the Fleet office pin themselves dark inside an app in another theme
    expect(css).toContain(DARK);
  });

  describe.each(THEMES)("$name", ({ name, scheme }) => {
    it("defines every dark token, and none the dark theme lacks", () => {
      const dark = tokens("dark");
      const own = tokens(name);
      expect(dark.filter((t) => !own.includes(t))).toEqual([]);
      expect(own.filter((t) => !dark.includes(t))).toEqual([]);
    });

    it("defines no token twice", () => {
      const own = tokens(name);
      expect(own.filter((t, i) => own.indexOf(t) !== i)).toEqual([]);
    });

    it("declares its color-scheme so native controls follow", () => {
      expect(block(name)).toContain(`color-scheme: ${scheme};`);
    });

    // checked on the two surfaces text sits on: the canvas (ink) and the card (ink-800)
    it.each(FLOORS)("keeps %s at %s:1 or better on the canvas and the card", (token, floor) => {
      for (const surface of ["ink", "ink-800"]) {
        const ratio = contrast(rgb(name, token), rgb(name, surface));
        expect(ratio, `${token} on ${surface} is ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(floor);
      }
    });
  });
});
