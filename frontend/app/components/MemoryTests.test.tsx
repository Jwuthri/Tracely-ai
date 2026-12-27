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
