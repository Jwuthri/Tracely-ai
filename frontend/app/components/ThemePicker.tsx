"use client";

import { useEffect, useId, useRef, useState } from "react";
import { IconCheck } from "./icons";
import { THEMES, applyChoice, storedChoice, type ThemeChoice } from "@/app/lib/theme";

/* The theme menu in the top bar. The stored choice is painted onto <html> by the inline script
   in app/layout.tsx BEFORE first paint — this component only changes it and shows which one is
   on, so it never causes the flash it exists to avoid.
   It is a WAI-ARIA menu of radio items: arrows move, Home/End jump, Enter/Space pick, Escape
   closes and hands focus back to the button. Picking does not close it — the page repaints
   behind the menu, which is the preview, and trying the next one should be one more key. */

const CHOICES: { choice: ThemeChoice; label: string; hint: string }[] = [
  ...THEMES.map((t) => ({ choice: t.name, label: t.label, hint: t.hint })),
  { choice: "system", label: "System", hint: "Follows your device: Dark or Light" },
];

export function ThemePicker({ className = "" }: { className?: string }) {
  // Unknown until mounted: the server has no idea which theme this browser stored, and guessing
  // produces a hydration mismatch on every page load that is not the default.
  const [choice, setChoice] = useState<ThemeChoice | null>(null);
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const items = useRef<(HTMLButtonElement | null)[]>([]);
  const menuId = useId();

  useEffect(() => setChoice(storedChoice()), []);

  // Opening re-reads the choice (another tab may have changed it) and puts focus on the checked
  // item, so the arrows start from where the user is.
  useEffect(() => {
    if (!open) return;
    const current = storedChoice();
    setChoice(current);
    items.current[Math.max(0, CHOICES.findIndex((c) => c.choice === current))]?.focus();
    const outside = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  function pick(next: ThemeChoice) {
    applyChoice(next);
    setChoice(next);
  }

  function onMenuKey(e: React.KeyboardEvent) {
    const at = items.current.findIndex((el) => el === document.activeElement);
    const last = CHOICES.length - 1;
    const to =
      e.key === "ArrowDown" ? (at >= last ? 0 : at + 1)
      : e.key === "ArrowUp" ? (at <= 0 ? last : at - 1)
      : e.key === "Home" ? 0
      : e.key === "End" ? last
      : null;
    if (to !== null) {
      e.preventDefault();
      items.current[to]?.focus();
    } else if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "Tab") {
      setOpen(false); // focus moves on by itself; a menu left open behind it would be a trap
    }
  }

  const current = CHOICES.find((c) => c.choice === choice);
  return (
    <div ref={root} className={`relative ${className}`}>
      <button
        ref={trigger}
        type="button"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            setOpen(true);
          }
        }}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={current ? `Theme: ${current.label}` : "Theme"}
        title="Theme"
        className="grid h-8 w-8 place-items-center rounded-lg border border-line bg-ink-800 text-fg-faint transition-colors hover:border-signal/40 hover:text-fg aria-expanded:border-signal/40 aria-expanded:text-fg"
      >
        <IconTheme className="h-4 w-4" />
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label="Theme"
          onKeyDown={onMenuKey}
          className="absolute right-0 top-full z-50 mt-2 w-60 rounded-xl border border-line-bright bg-ink-800 p-1 shadow-pop"
        >
          {CHOICES.map((c, i) => {
            const on = c.choice === choice;
            return (
              <button
                key={c.choice}
                ref={(el) => {
                  items.current[i] = el;
                }}
                type="button"
                role="menuitemradio"
                aria-checked={on}
                tabIndex={-1}
                onClick={() => pick(c.choice)}
                className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left outline-none transition-colors hover:bg-hilite/[0.05] focus-visible:bg-hilite/[0.07] focus-visible:ring-1 focus-visible:ring-signal/60"
              >
                <Swatch choice={c.choice} />
                <span className="min-w-0 flex-1">
                  <span className={`block text-[13px] ${on ? "font-medium text-fg" : "text-fg-muted"}`}>{c.label}</span>
                  <span className="block truncate text-[11px] text-fg-faint">{c.hint}</span>
                </span>
                {on && <IconCheck className="h-4 w-4 shrink-0 text-signal" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/* A theme's own canvas, text and accent. It names no colour: the chip pins itself to the theme
   with data-theme (the same mechanism that keeps the marketing page dark), so the tokens inside
   it resolve to that theme's values whatever the app is set to. */
function Swatch({ choice }: { choice: ThemeChoice }) {
  if (choice === "system") {
    return (
      <span aria-hidden className="flex h-7 w-10 shrink-0 overflow-hidden rounded-md border border-line-bright">
        <Chip theme="dark" className="flex-1" />
        <Chip theme="light" className="flex-1" />
      </span>
    );
  }
  return (
    <span aria-hidden className="flex h-7 w-10 shrink-0 overflow-hidden rounded-md border border-line-bright">
      <Chip theme={choice} className="flex-1" />
    </span>
  );
}

function Chip({ theme, className }: { theme: string; className: string }) {
  return (
    <span data-theme={theme} className={`flex items-center justify-center gap-0.5 bg-ink ${className}`}>
      <span className="h-1.5 w-1.5 rounded-full bg-fg" />
      <span className="h-1.5 w-1.5 rounded-full bg-signal" />
    </span>
  );
}

function IconTheme(p: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" {...p}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 3a9 9 0 0 1 0 18Z" fill="currentColor" />
    </svg>
  );
}
