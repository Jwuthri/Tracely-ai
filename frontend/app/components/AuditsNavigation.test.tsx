import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AuditsManager } from "./AuditsManager";
import { incidentDemo } from "@/app/lib/incidentDemo";

vi.mock("next/navigation", () => ({ usePathname: () => null, useRouter: () => ({refresh: vi.fn()}) }));
afterEach(() => {
  localStorage.removeItem("tracely.advanced.v1");
  vi.unstubAllGlobals();
});

const props = {
  report: {runs: [], sweeps: []}, composing: false, findings: null, schedules: null,
  initial: [], agents: [], catalog: {validity: [], behaviours: [], presets: [], sandbox: { available: false, network: false }},
};

it("exposes four primary views and preserves demo mode in the tools and Autopilot", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<AuditsManager {...props} tab="overview" demo />);
  const tabs = within(screen.getByRole("navigation", {name:"Audit views"}));
  expect(tabs.getAllByRole("link").map(l=>l.textContent)).toEqual(["Overview","Runs","Findings","Automation"]);
  expect(tabs.getByRole("link", {current:"page"})).toHaveTextContent("Overview");
  expect(tabs.getByRole("link", {name:"Runs"})).toHaveAttribute("href", "/audits?tab=audits&demo=1");
  expect(screen.getByRole("link", {name:/Try Autopilot/})).toHaveAttribute("href", incidentDemo.autopilot);
  const tools = screen.getByText("More tools").closest("details")!;
  expect(tools.open).toBe(false);
  fireEvent.click(screen.getByText("More tools"));
  expect(tools.open).toBe(true);
  expect(screen.getByRole("link",{name:"Memory tests"})).toHaveAttribute("href","/audits?tab=memory&demo=1");
  expect(fetch).not.toHaveBeenCalled();
});

it("expands secondary actions in advanced mode and keeps workspace links live", () => {
  localStorage.setItem("tracely.advanced.v1","1");
  render(<AuditsManager {...props} tab="audits" demo={false} />);
  expect(screen.getByText("More tools").closest("details")).toHaveAttribute("open");
  expect(screen.getByRole("link",{name:"Safety rules"})).toHaveAttribute("href","/audits?tab=rules&demo=0");
  expect(screen.getByRole("link",{name:"Petri Autopilot →"})).toHaveAttribute("href","/audits/autopilot");
  expect(screen.getByRole("link",{name:"Create audit"})).toHaveAttribute("href","/audits?tab=audits&new=1");
});
