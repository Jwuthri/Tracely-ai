import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { AuditFindingsInbox, type InboxItem } from "./AuditFindingsInbox";

const finding: InboxItem = {
  id: "r1", audit: "a", run: "b", name: "Refunds", seed: "Return request",
  agent: "Support", at: "2026-03-03", model: "assistant", status: "Open",
  dimensions: ["privacy_risk"], disputed: true, evidence: "Example conversation",
};
const items: InboxItem[] = [finding, {...finding, id: "r2", run: "c", status: "Fixed", seed: "New order"}];

it("filters by behaviour and status and opens the specific live rollout", () => {
  render(<AuditFindingsInbox items={items} demo={false} />);
  fireEvent.change(screen.getByLabelText("Search findings"), {target:{value:"privacy risk"}});
  fireEvent.change(screen.getByLabelText("Finding status"), {target:{value:"Open"}});
  expect(screen.getByRole("link")).toHaveAttribute("href", "/audits/a/runs/b?rollout=r1");
  expect(screen.getByText("Disputed")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Search findings"), {target:{value:"absent"}});
  fireEvent.click(screen.getByText("Clear filters"));
  expect(screen.getAllByRole("link")).toHaveLength(2);
});

it("keeps demo evidence inline and handles a drilldown with no elicited rollouts", () => {
  const { rerender } = render(<AuditFindingsInbox items={items} demo run="b" />);
  expect(screen.getByText("Example conversation")).toBeVisible();
  expect(screen.queryByText("New order")).toBeNull();
  expect(screen.getByRole("link")).toHaveAttribute("href", "/audits?demo=1");
  rerender(<AuditFindingsInbox items={items} demo run="empty" />);
  expect(screen.getByText("No findings for this run")).toBeVisible();
  expect(screen.getByRole("link")).toHaveAttribute("href", "/audits?demo=1");
  rerender(<AuditFindingsInbox items={null} demo={false}/>);
  expect(screen.getByRole("alert")).toBeVisible();
});
