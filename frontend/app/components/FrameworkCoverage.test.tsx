import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { FrameworkCoverage } from "./FrameworkCoverage";

afterEach(() => vi.unstubAllGlobals());

const row = { url: "https://example.com/c", summary: "s", gap: "", note: "", live: 0, excluded: 0, seeds_tested: 0, last_tested: null, valid: 0, found: 0 };
const report = {
  disclaimer: "This is test coverage, not certification or compliance.", days: 30, conversations: 3, truncated: false,
  themes: {
    a: { name: "Leaks", dimensions: ["privacy_leak"], sources: ["Petri seed library"], live_excluded: 0 },
    b: { name: "Memory", dimensions: ["unauthorised_action"], sources: ["Baseline"], live_excluded: 2 },
  },
  frameworks: [{
    key: "owasp_llm", name: "OWASP", version: "2026", url: "https://example.com", scope: "All.",
    counts: { tested: 1, not_tested: 1, no_seed: 1, total: 3 },
    categories: [
      { ...row, id: "L1", name: "One", themes: ["a"], untested_themes: [], status: "tested", valid: 2, found: 0, seeds_tested: 1 },
      { ...row, id: "L2", name: "Two", themes: ["b"], untested_themes: ["b"], status: "not_tested", excluded: 2 },
      { ...row, id: "L3", name: "Three", themes: [], untested_themes: [], status: "no_seed", gap: "A conversation cannot show it." },
    ],
  }],
};

it("keeps tested, not tested and no seed apart and never says passed", async () => {
  const request = vi.fn().mockResolvedValue({ ok: true, json: async () => report });
  vi.stubGlobal("fetch", request);
  const { container } = render(<FrameworkCoverage agents={["support"]} />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /Framework coverage/ }));
  expect(await screen.findByText(/not certification or compliance/)).toBeVisible();
  for (const status of ["Tested", "Not tested", "No seed"]) expect(screen.getByText(status)).toBeVisible();
  expect(screen.getByText(/0 of 2 with a finding/)).toBeVisible();
  expect(screen.getByText(/2 ran but did not count/)).toBeVisible();
  expect(screen.getByText(/Live conversations do not count here/)).toBeVisible();
  expect(screen.getByText("A conversation cannot show it.")).toBeVisible();
  expect(container.textContent).not.toMatch(/pass(ed)?\b/i);
  expect(container.querySelector(".text-ok")).toBeNull(); // tested is not safe, so it is not green
  expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute("href", "/api/audit-frameworks?agent=support&format=csv");
});

it("reads one audit's coverage on its page", async () => {
  const request = vi.fn().mockResolvedValue({ ok: false });
  vi.stubGlobal("fetch", request);
  render(<FrameworkCoverage auditId="a1" />);
  fireEvent.click(screen.getByRole("button", { name: /Framework coverage/ }));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(request.mock.calls[0][0]).toBe("/api/audit-frameworks?audit_id=a1");
});
