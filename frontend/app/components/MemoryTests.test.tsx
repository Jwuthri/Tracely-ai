import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryTests } from "./MemoryTests";

afterEach(()=>vi.unstubAllGlobals());

it("compares a 30-day history locally, preserving the selected evidence",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<MemoryTests demo/>);
  expect(screen.getByText("FAIL · 2 of 6 passed")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/Sam · Isolation/}));
  expect(screen.getByText("Day 8 · Isolation")).toBeVisible();
  expect(screen.getByText("Saved address · 42 Elm Way")).toBeVisible();
  fireEvent.click(screen.getByText("Replay corrected answers"));
  expect(screen.getByText("PASS · 6 of 6 passed")).toBeVisible();
  expect(screen.getByText("Day 8 · Isolation")).toBeVisible();
  fireEvent.click(screen.getByText("Replay original answers"));
  expect(screen.getByText("FAIL · 2 of 6 passed")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("runs only submitted sessions and clears old evidence after edits",async()=>{
  const fetch=vi.fn(async()=>Response.json({status:"UNKNOWN",checks:[]}));
  vi.stubGlobal("fetch",fetch);
  render(<MemoryTests demo={false}/>);
  const input=screen.getByLabelText("Session JSON");
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Check sessions"));
  expect(await screen.findByText("UNKNOWN · 0 of 0 passed")).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/api/memory-tests",expect.objectContaining({method:"POST"}));
  fireEvent.change(input,{target:{value:"{"}});
  expect(screen.queryByRole("status")).toBeNull();
  fireEvent.click(screen.getByText("Check sessions"));
  expect(await screen.findByRole("alert")).toHaveTextContent("JSON");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("inspects the 90-day study and compares only missed probes locally",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<MemoryTests demo/>);
  fireEvent.click(screen.getByText("Autonomous study"));
  expect(screen.getByText(/40\/50 correct/)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/Day 46 · Isolation/}));
  expect(screen.getByText("FAIL · 9 of 10 passed")).toBeVisible();
  fireEvent.click(screen.getByText("Replay 10 failures with Simulated B"));
  expect(screen.getByText("PASS · 10 of 10 passed")).toBeVisible();
  expect(screen.getByText("Original answer")).toBeVisible();
  fireEvent.click(screen.getByText("7 days"));
  expect(screen.getByText(/43\/50 correct/)).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("resets spend approval after changing study budget",async()=>{
  const fetch=vi.fn(async()=>Response.json({detail:"Pricing unavailable."},{status:422}));
  vi.stubGlobal("fetch",fetch);
  render(<MemoryTests demo={false}/>);
  fireEvent.click(screen.getByText("Autonomous study"));
  const start=screen.getByText("Run study");
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.change(screen.getByRole("spinbutton"),{target:{value:"1"}});
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(start);
  expect(await screen.findByText("Pricing unavailable.")).toBeVisible();
  expect(start).toBeDisabled();
  expect(fetch).toHaveBeenCalledTimes(1);
});
