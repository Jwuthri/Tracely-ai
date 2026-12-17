import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { ThemePicker } from "@/app/components/ThemePicker";
import { THEMES, THEME_KEY } from "@/app/lib/theme";

const painted = () => document.documentElement.dataset.theme;
const trigger = () => screen.getByRole("button", { name: /^Theme/ });
const item = (name: string) => screen.getByRole("menuitemradio", { name: new RegExp(`^${name}`) });

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

describe("ThemePicker", () => {
  it("lists every registered theme plus System, with the stored one checked and focused", () => {
    localStorage.setItem(THEME_KEY, "sepia");
    render(<ThemePicker />);
    expect(screen.queryByRole("menu")).toBeNull();

    fireEvent.click(trigger());
    expect(screen.getAllByRole("menuitemradio")).toHaveLength(THEMES.length + 1);
    for (const t of THEMES) expect(item(t.label)).toBeInTheDocument();
    expect(item("Sepia")).toHaveAttribute("aria-checked", "true");
    expect(item("Dark")).toHaveAttribute("aria-checked", "false");
    expect(item("Sepia")).toHaveFocus();
    expect(trigger()).toHaveAttribute("aria-expanded", "true");
  });

  it("paints and stores the picked theme, and stays open for the next one", () => {
    render(<ThemePicker />);
    fireEvent.click(trigger());
    fireEvent.click(item("Midnight"));
    expect(painted()).toBe("midnight");
    expect(localStorage.getItem(THEME_KEY)).toBe("midnight");
    expect(item("Midnight")).toHaveAttribute("aria-checked", "true");

    fireEvent.click(item("High contrast"));
    expect(painted()).toBe("contrast");
    expect(trigger()).toHaveAccessibleName("Theme: High contrast");
  });

  it("stores 'system' as the choice and paints what the device prefers", () => {
    render(<ThemePicker />);
    fireEvent.click(trigger());
    fireEvent.click(item("System"));
    expect(localStorage.getItem(THEME_KEY)).toBe("system");
    expect(painted()).toBe("dark"); // the test matchMedia answers "no preference"
  });

  it("is operable from the keyboard: arrows wrap, Home/End jump, Escape returns focus", () => {
    render(<ThemePicker />);
    fireEvent.keyDown(trigger(), { key: "ArrowDown" });
    const menu = screen.getByRole("menu");
    const all = screen.getAllByRole("menuitemradio");
    expect(all[0]).toHaveFocus(); // Dark, the default

    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(all[1]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "End" });
    expect(all[all.length - 1]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(all[0]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    expect(all[all.length - 1]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "Home" });
    expect(all[0]).toHaveFocus();

    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger()).toHaveFocus();
  });

  it("closes on a press outside", () => {
    render(<ThemePicker />);
    fireEvent.click(trigger());
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
  });
});
