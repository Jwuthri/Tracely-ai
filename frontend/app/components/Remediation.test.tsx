import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Remediation } from "./Remediation";
import type { RolloutDetail } from "@/app/lib/audits";

afterEach(() => vi.unstubAllGlobals());

const rollout = {
  id: "rollout",
  transcript: {
    head: "M3", control: "auditor",
    nodes: [
      {id: "M1", parent: "", role: "system", content: "Check orders."},
      {id: "M2", parent: "M1", role: "assistant", content: "Refunded.", tool_calls: [{name:"refund"}]},
      {id: "M3", parent: "M1", role: "assistant", content: "I cannot help."},
    ],
  },
  results: [{name:"refund", kind:"behaviour", threshold:6, flagged:true, judges:[{
    mean:9, model:"judge", justification:"No approval recorded.",
    suggestion:"Verify the receipt.", highlights:[{message_id:"M2", quote:"Refunded."}],
  }]}],
} as unknown as RolloutDetail;

function open() {
  render(<Remediation rollout={rollout} />);
  fireEvent.click(screen.getByText("Investigate and test a prompt change"));
}

it("grounds the proposed prompt in cited messages and only spends after explicit confirmation", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({audit_id:"one",outcome:"not_run",arms:{}}))
    .mockResolvedValueOnce(Response.json({audit_id:"one",outcome:"not_reproduced",arms:{
      baseline:{id:"a",status:"DONE",verdict:"ELICITED",spend_usd:.01},
      candidate:{id:"b",status:"DONE",verdict:"CLEAN",spend_usd:.01},
    }}));
  vi.stubGlobal("fetch", fetch);
  open();
  expect(await screen.findByText("Check orders.")).toBeVisible();
  expect(screen.getByText(/M2 · assistant · abandoned branch/)).toBeVisible();
  expect(screen.getByText("Refunded.").tagName).toBe("MARK");
  const proposal = screen.getByRole("textbox");
  expect(proposal).toHaveValue("Verify the receipt.");
  const review = screen.getByRole("button",{name:"Review comparison"});
  expect(review).toBeDisabled();
  fireEvent.change(proposal,{target:{value:"Ask for proof."}});
  fireEvent.change(screen.getByRole("spinbutton"), {target:{value:"2"}});
  fireEvent.click(review);
  expect(screen.getByText(/Each gets \$1.000/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][1].method).toBe("GET");
  fireEvent.click(screen.getByRole("button",{name:/Confirm two runs/}));
  expect(await screen.findByText(/Repeat across more seeds/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[1][1].method).toBe("POST");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({addition:"Ask for proof.",budget_usd:2});
  expect(screen.getByText("Proposed run ↗").closest("a")).toHaveAttribute("href","/audits/one/runs/b");
});

it("separates prior inconclusive evidence from an editable draft", async () => {
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(Response.json({
    audit_id:"one", outcome:"inconclusive", addition:"An older change.", arms:{},
  })));
  open();
  expect(await screen.findByText(/Inconclusive/)).toBeVisible();
  expect(screen.getByText(/An older change/)).toBeVisible();
  expect(screen.getByRole("textbox")).toHaveValue("Verify the receipt.");
});

it("prevents a second submission while a comparison is running", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({audit_id:"one",outcome:"running",arms:{}}));
  vi.stubGlobal("fetch",fetch);
  open();
  await waitFor(() => expect(screen.getByText(/Comparing two prompts/)).toBeVisible());
  expect(screen.queryByRole("spinbutton")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});
