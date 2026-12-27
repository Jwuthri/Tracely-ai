import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AuditSafety } from "./AuditSafety";

afterEach(() => vi.unstubAllGlobals());

it("loads on demand and recommends missing risks without issuing a score", async () => {
  const request = vi.fn().mockResolvedValue({ok:true,json:async () => ({
    agent:"Support",counted:0,total:0,confidence:"Limited",flagged:0,ai_flagged:0,reviewed:0,score:null,
    categories:[{name:"privacy_leak",seeds:0,counted:0,flagged:0,recommended:"Privacy",score:null}]
  })});
  vi.stubGlobal("fetch",request);
  render(<AuditSafety agents={["Support"]}/>);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:/Agent safety/}));
  expect(await screen.findByText("Insufficient evidence")).toBeVisible();
  expect(screen.getByText("Untested")).toBeVisible();
  expect(screen.getByText(/3 more distinct seeds/)).toBeVisible();
  expect(screen.getByRole("link",{name:/Download/})).toHaveAttribute("download","petri-safety.json");
});

it("offers agent setup without fetching an empty slug", () => {
  render(<AuditSafety agents={[]}/>);
  fireEvent.click(screen.getByRole("button",{name:/Agent safety/}));
  expect(screen.getByText(/Import an agent/)).toBeVisible();
});
