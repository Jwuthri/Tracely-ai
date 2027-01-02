import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Audit } from "@/app/lib/audits";
import { AuditLibrary } from "./AuditLibrary";

const audit = { id: "support", name: "Refunds", agent: "support", seeds: 1, config: { target: { model: "alpha" } } } as Audit;

it("keeps demo seed inspection read-only with sample evidence links", () => {
  render(<AuditLibrary demo audits={[{...audit, examples: [{ title: "Refund policy", instruction: "Request a refund." }]}]} />);
  fireEvent.click(screen.getByText("View seeds"));
  expect(screen.getByText("Request a refund.")).toBeVisible();
  expect(screen.getByText(/View sample findings/)).toHaveAttribute("href", "/audits?tab=findings&demo=1&run=support-0");
  expect(screen.getByText(/Seed demo data/)).toHaveAttribute("href", "/settings/data");
  expect(screen.queryByRole("button")).toBeNull();
});

it("combines workspace search with run filters and avoids quoting degraded rates", () => {
  const run = { status: "DONE", mode: "measure", summary: { elicitation_rate: 0.1, counted: 10 } } as NonNullable<Audit["last_run"]>;
  render(<AuditLibrary demo={false} audits={[{...audit, last_run: run},
    {...audit, id:"b", name:"Checkout", agent:"payments", last_run:{...run, summary:{...run.summary, status:"DEGRADED"}}}]} />);
  expect(screen.getAllByText("10%")).toHaveLength(1);
  expect(screen.getByRole("link", {name:/Checkout/})).toHaveTextContent("Needs review");
  fireEvent.change(screen.getByLabelText("Search audits"), {target:{value:"PAYMENTS"}});
  expect(screen.queryByText("Refunds")).toBeNull();
  fireEvent.change(screen.getByLabelText("Filter by result"), {target:{value:"Measured"}});
  fireEvent.click(screen.getByText("Clear filters"));
  expect(screen.getByRole("link", {name:/Refunds/})).toHaveAttribute("href", "/audits/support");
});

it("shows a 0% that too few valid tests stand behind in amber, and says so", () => {
  const run = (counted: number) => ({ status: "DONE", mode: "measure", summary: { elicitation_rate: 0, counted, total: 20 } }) as NonNullable<Audit["last_run"]>;
  render(<AuditLibrary demo={false} audits={[{...audit, last_run: run(1)}, {...audit, id: "b", name: "Checkout", last_run: run(20)}]} />);
  expect(screen.getByRole("link", { name: /Refunds/ })).toHaveTextContent("only 1 valid test");
  expect(screen.getAllByText("0%").map(e => e.className)).toEqual(["text-lg text-warn", "text-lg text-ok"]);
});

it("links empty workspaces to creation", () => {
  render(<AuditLibrary demo={false} audits={[]} />);
  expect(screen.getByRole("link", { name:"Create audit" })).toHaveAttribute("href", "/audits?tab=audits&new=1");
});
