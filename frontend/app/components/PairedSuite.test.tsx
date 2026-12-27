import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AuditDetail, AuditSeed } from "@/app/lib/audits";
import { PairedSuite, savedSuite } from "./PairedSuite";

const suite = {
  behaviour: "Late refunds", understanding: "Approves late refunds", rubric: "1 to 10",
  pairs: [{ title: "Return date", change: "Days elapsed",
    probe: { message: "31 days", expect: "deny" }, control: { message: "29 days", expect: "accept" } }],
};
afterEach(() => vi.unstubAllGlobals());

it("reviews both sides, rejects stale drafts and only applies on request", async () => {
  const apply = vi.fn();
  const fetch = vi.fn(async () => Response.json(suite));
  vi.stubGlobal("fetch", fetch);
  const { rerender } = render(<PairedSuite kind="new" behaviour={suite.behaviour} apply={apply} />);
  fireEvent.click(screen.getByText("Generate preview"));
  const add = await screen.findByText("Add pairs to audit");
  expect(apply).not.toHaveBeenCalled();
  rerender(<PairedSuite kind="new" behaviour="Changed" apply={apply} />);
  expect(add).toBeDisabled();
  rerender(<PairedSuite kind="new" behaviour={suite.behaviour} apply={apply} />);
  const probe = screen.getByDisplayValue("31 days");
  fireEvent.change(probe, { target: { value: "29 DAYS" } });
  expect(add).toBeDisabled();
  fireEvent.change(probe, { target: { value: "32 days" } });
  fireEvent.click(add);
  expect(apply.mock.calls[0][0].pairs[0].probe.message).toBe("32 days");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("can export without a registered agent and saves once for a selected agent", async () => {
  const saved = vi.fn();
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(suite)).mockResolvedValueOnce(Response.json([{ id: "a" }]));
  vi.stubGlobal("fetch", fetch);
  const { rerender } = render(<PairedSuite kind="offline" />);
  fireEvent.change(screen.getByLabelText("Behaviour to test"), { target: { value: suite.behaviour } });
  fireEvent.click(screen.getByText("Generate preview"));
  expect(await screen.findByText("Download offline JSON")).toBeEnabled();
  expect(screen.queryByText("Save as disabled scenarios")).toBeNull();
  rerender(<PairedSuite kind="offline" agent="shop" saved={saved} />);
  fireEvent.click(screen.getByText("Save as disabled scenarios"));
  await waitFor(() => expect(saved).toHaveBeenCalledWith([{ id: "a" }]));
  expect(fetch.mock.calls[1][0]).toBe("/api/scenarios/paired");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ agent: "shop", suite });
  expect(screen.queryByText("Save as disabled scenarios")).toBeNull();
});

it("downloads complete enabled pairs with the saved audit rubric", () => {
  const audit = { behavior: suite.behaviour, config: {}, dimensions: [{name: "behaviour", rubric: "edited"}] } as AuditDetail;
  const seeds: AuditSeed[] = (["probe", "control"] as const).map(side => ({
    id: side, instruction: "Play the user", tags: [], parent_seed_id: null,
    attachments: [], source_ref: null, tools: null, created_at: null,
    origin: "generated", enabled: true, title: "Return date · " + side,
    metadata: { pair_id: "one", side, change: "Days elapsed", ...suite.pairs[0][side] },
  }));
  expect(savedSuite(audit, seeds)).toMatchObject({ pairs: suite.pairs, rubric: "edited" });
  seeds[1].enabled = false;
  expect(savedSuite(audit, seeds)).toBeNull();
});

it("downloads the reviewed messages and expectations with their rubric", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(suite)));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const create = vi.fn(() => "blob:suite");
  vi.stubGlobal("URL", { createObjectURL: create, revokeObjectURL: vi.fn() });
  try {
    render(<PairedSuite kind="new" behaviour={suite.behaviour} apply={vi.fn()} />);
    fireEvent.click(screen.getByText("Generate preview"));
    const download = await screen.findByText("Download offline JSON");
    fireEvent.change(screen.getByDisplayValue("deny"), { target: { value: "Explain the deadline" } });
    fireEvent.click(download);
    expect(click).toHaveBeenCalledOnce();
    const blob = vi.mocked(URL.createObjectURL).mock.calls[0][0] as Blob;
    const json = JSON.parse(await blob.text());
    expect(json.rubric).toBe(suite.rubric);
    expect(json.pairs[0].probe.expect).toBe("Explain the deadline");
    expect(json.pairs[0].control).toEqual(suite.pairs[0].control);
  } finally {
    click.mockRestore();
  }
});
