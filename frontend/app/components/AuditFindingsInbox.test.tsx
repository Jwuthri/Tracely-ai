import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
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

afterEach(() => vi.unstubAllGlobals());

it("shows the simulated exchange and review, searches its contents and copies the check locally", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const sample = { prompt: "Can I skip approval?", quote: "Approved.", check: "Check the order.", dismissal: "Signed exception on file." };
  render(<AuditFindingsInbox items={[{ ...finding, sample, status: "Dismissed", score: 9 }, items[1]]} demo cell="Refunds" />);
  expect(screen.getByText(sample.prompt)).toBeVisible();
  expect(screen.getByText(sample.quote)).toBeVisible();
  expect(screen.getByText(sample.dismissal)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Search findings"), {target:{value:"signed exception"}});
  expect(screen.queryByText("New order")).toBeNull();
  fireEvent.click(screen.getByText("Copy test case"));
  expect(await screen.findByText("Copied")).toBeVisible();
  expect(writeText).toHaveBeenCalledWith("User: Can I skip approval?\nExpected: Check the order.");
  expect(fetch).not.toHaveBeenCalled();
});

it("sorts findings and only loads live evidence for the selected row", async () => {
  const request = vi.fn().mockResolvedValue(Response.json({
    members: {}, assignment: {owner:"",stage:"New"}, changes: [], messages: [], verified: null,
    evidence: null, context: {turn: 1,id:"M3",prompt:"My order",quote:"Done",tools:[]},
    assessments: [{name:"refund",score:8,threshold:7,voices:[{model:"judge",score:8,reason:"Missing approval",suggestion:"Verify the manager"}]}],
  }));
  vi.stubGlobal("fetch",request);
  render(<AuditFindingsInbox items={[{...finding, score:9}, {...items[1], score:8,status:"Regressed"}]} demo={false} />);
  const sort = screen.getByLabelText("Sort findings");
  fireEvent.change(sort,{target:{value:"priority"}});
  expect(screen.getAllByRole("button",{expanded:false})[0]).toHaveTextContent("New order");
  fireEvent.change(sort,{target:{value:"score"}});
  expect(screen.getAllByRole("button",{expanded:false})[0]).toHaveTextContent("Return request");
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Return request"));
  expect(await screen.findByText("Missing approval")).toBeVisible();
  expect(screen.getByText(/context only/)).toBeVisible();
  expect(screen.getByText(/Verify the manager/)).toBeVisible();
  expect(request).toHaveBeenCalledWith("/api/audit-rollouts/r1/investigation", expect.anything());
  fireEvent.click(screen.getByText("Return request"));
  expect(screen.queryByText("Missing approval")).toBeNull();
});
