/* The theme registry. One module names every theme, so the three places that must agree — the
   [data-theme] blocks in globals.css, the pre-paint script in app/layout.tsx and the picker in
   components/ThemePicker.tsx — are all checked against the same list (globals.theme.test.ts,
   lib/theme.test.ts). No "use client": the server layout imports the script from here. */

export const THEME_KEY = "tracely-theme";

export type ThemeName = "dark" | "light" | "contrast" | "midnight" | "sepia";
/** What the user picks and what localStorage holds. "system" is a choice, never a palette. */
export type ThemeChoice = ThemeName | "system";

export type ThemeInfo = {
  name: ThemeName;
  label: string;
  hint: string;
  /** The `color-scheme` its block declares, which is what native controls render in. */
  scheme: "dark" | "light";
};

/** Every palette, in menu order. Each one is a [data-theme="<name>"] block in globals.css. */
export const THEMES: readonly ThemeInfo[] = [
  { name: "dark", label: "Dark", hint: "The default", scheme: "dark" },
  { name: "light", label: "Light", hint: "Cool white", scheme: "light" },
  { name: "midnight", label: "Midnight", hint: "Dim navy", scheme: "dark" },
  { name: "sepia", label: "Sepia", hint: "Warm paper", scheme: "light" },
  { name: "contrast", label: "High contrast", hint: "Black, white, bright borders", scheme: "dark" },
];

export const DEFAULT_THEME: ThemeName = "dark";

const PREFERS_LIGHT = "(prefers-color-scheme: light)";

const isTheme = (value: unknown): value is ThemeName => THEMES.some((t) => t.name === value);

/** A stored value → a choice. Anything we do not know (an old build's name, a typo, nothing at
 *  all) is the default, so a stale localStorage can never leave the page without a palette. */
export function parseChoice(stored: string | null): ThemeChoice {
  return stored === "system" || isTheme(stored) ? stored : DEFAULT_THEME;
}

/** A choice → the palette to paint. */
export function resolveTheme(choice: ThemeChoice, prefersLight: boolean): ThemeName {
  if (choice === "system") return prefersLight ? "light" : "dark";
  return choice;
}

/** The choice this browser stored, or the default. */
export function storedChoice(): ThemeChoice {
  try {
    return parseChoice(localStorage.getItem(THEME_KEY));
  } catch {
    return DEFAULT_THEME; // private mode / storage disabled
  }
}

/** Paint a choice onto <html> and remember it. */
export function applyChoice(choice: ThemeChoice) {
  const prefersLight = window.matchMedia?.(PREFERS_LIGHT).matches ?? false;
  document.documentElement.dataset.theme = resolveTheme(choice, prefersLight);
  try {
    localStorage.setItem(THEME_KEY, choice);
  } catch {
    // private mode / storage disabled: the theme still applies for this page
  }
}

/* The pre-paint script, inlined into <head> by app/layout.tsx. It runs before the first paint,
   so it cannot import anything: it is a string, and it repeats parseChoice + resolveTheme in
   plain ES5. lib/theme.test.ts runs it against both functions for every stored value.
   Beyond the first paint it also re-applies when the OS scheme flips (only "system" changes)
   and when another tab picks a theme — on every page, including the ones with no picker. */
export const THEME_INIT_SCRIPT = `(function(){var K=${JSON.stringify(THEME_KEY)},T=${JSON.stringify(
  THEMES.map((t) => t.name),
)},D=${JSON.stringify(DEFAULT_THEME)},m=window.matchMedia?window.matchMedia(${JSON.stringify(
  PREFERS_LIGHT,
)}):null;function a(){var c=null;try{c=localStorage.getItem(K)}catch(e){}document.documentElement.dataset.theme=c==="system"?(m&&m.matches?"light":"dark"):(T.indexOf(c)>-1?c:D)}a();if(m&&m.addEventListener)m.addEventListener("change",a);window.addEventListener("storage",function(e){if(e.key===K||e.key===null)a()})})()`;
