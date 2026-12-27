import { render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import Assurance from "./page";

afterEach(() => vi.unstubAllGlobals());

it.each(["reliability","adaptive","world","policy"])("keeps the %s demo isolated from workspace requests", async tab => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(await Assurance({searchParams: Promise.resolve({tab,demo:"1"})}));
  const links = within(screen.getByRole("navigation",{name:"Assurance tools"})).getAllByRole("link");
  expect(links).toHaveLength(4);
  expect(links.every(link => link.getAttribute("href")?.endsWith("demo=1"))).toBe(true);
  expect(links.find(link => link.getAttribute("aria-current")==="page")?.getAttribute("href")).toContain("tab="+tab);
  expect(screen.getByRole("link",{name:"View workspace"}).getAttribute("href")).toBe("/assurance?tab="+tab+"&demo=0");
  expect(request).not.toHaveBeenCalled();
});
