import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AuditFindingsInbox, type InboxItem } from "./AuditFindingsInbox";

const item: InboxItem = {
  id:"r", audit:"a", run:"run", agent:"shop", dimensions:["refund", "fraud"], model:"test",
  name:"Orders", seed:"New order", status:"Open", at:"2026-01-01", evidence:"Sample refund",
};
const items = [item, {...item, id:"b", dimensions:["fraud","refund"]}, {...item, id:"c", audit:"other"}];

afterEach(() => vi.unstubAllGlobals());

it("groups by audit and sorted behaviours, and keeps samples isolated", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch",request);
  render(<AuditFindingsInbox items={items} demo />);
  fireEvent.click(screen.getByText("Group findings"));
  fireEvent.click(screen.getByText(/2 findings/));
  expect(screen.getByText(/Sample refund/)).toBeVisible();
  expect(screen.queryByLabelText("Owner")).toBeNull();
  expect(request).not.toHaveBeenCalled();
});

it("loads a cited turn and the verified prefix lazily, then saves group triage", async () => {
  const request = vi.fn().mockResolvedValueOnce({ ok:true, json:async () => ({
    members:{u:"Alex"}, assignment:{owner:"",stage:"New"}, changes:["Model"], messages:["Refund"],
    evidence:{id:"M2",turn:1,quote:"Sent",prompt:"Refund",tools:["refund"]},
    verified:{gate:"g",trace:"t",length:1,expectation:"Verify approval"},
  }) }).mockResolvedValueOnce({ok:true});
  vi.stubGlobal("fetch",request);
  render(<AuditFindingsInbox items={items} demo={false} />);
  fireEvent.click(screen.getByText("Group findings"));
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/2 findings/));
  expect(await screen.findByText("Sent")).toBeVisible();
  expect(screen.getByText(/Failing trace/)).toHaveAttribute("href", "/traces/t");
  fireEvent.change(screen.getByLabelText("Owner"), {target:{value:"u"}});
  fireEvent.change(screen.getByLabelText("Remediation"), {target:{value:"Investigating"}});
  fireEvent.click(screen.getByText("Save group"));
  await waitFor(() => expect(screen.getByText("Saved")).toBeDisabled());
  expect(request).toHaveBeenLastCalledWith("/api/audit-rollouts/r/investigation",
    expect.objectContaining({method:"PATCH", body:JSON.stringify({owner:"u", stage:"Investigating"})}));
  request.mockResolvedValueOnce({ok:true, json:async () => ({id:"copy"})});
  fireEvent.click(screen.getByText("Save as disabled scenario"));
  expect(await screen.findByText(/Open disabled scenario/)).toHaveAttribute("href","/scenarios?scenario=copy");
  expect(request).toHaveBeenLastCalledWith("/api/audit-rollouts/r/investigation",
    expect.objectContaining({method:"POST",body:JSON.stringify({gate:"g"})}));
});
