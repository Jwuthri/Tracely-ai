import { render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import Assurance from "./page";

afterEach(() => vi.unstubAllGlobals());

const tabs = ["reliability", "coverage", "quality", "adaptive", "world", "policy"];

it.each(tabs)("keeps the %s demo isolated from workspace requests", async tab => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(await Assurance({searchParams: Promise.resolve({tab,demo:"1"})}));
  const links = within(screen.getByRole("navigation",{name:"Assurance tools"})).getAllByRole("link");
  expect(links.map(link => link.getAttribute("href"))).toEqual(
    tabs.map(id => "/assurance?tab=" + id + "&demo=1")
  );
  expect(links.find(link => link.getAttribute("aria-current")==="page")?.getAttribute("href")).toContain("tab="+tab);
  expect(screen.getByRole("link",{name:"View workspace"}).getAttribute("href")).toBe("/assurance?tab="+tab+"&demo=0");
  expect(request).not.toHaveBeenCalled();
});
