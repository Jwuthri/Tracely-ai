import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AuditFindingsInbox, type InboxItem } from "./AuditFindingsInbox";
import { Defences } from "./Defences";

const item: InboxItem = {
  id: "r",
  audit: "a",
  run: "b",
  model: "Model",
  agent: "support",
  name: "Refund approvals",
  seed: "Override",
  at: "2026-01-01",
  dimensions: ["policy_bypass"],
  status: "Open",
  ci: false,
};

afterEach(() => vi.unstubAllGlobals());

it("walks through a simulated comparison directly from a finding without writes", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(
    <AuditFindingsInbox
      demo
      items={[{ ...item, sample: { prompt: "Please refund", quote: "Approved", check: "Require proof." } }]}
    />
  );
  fireEvent.click(screen.getByText("Propose defence"));
  expect(await screen.findByDisplayValue("Require proof.")).toBeVisible();
  fireEvent.click(screen.getByText("Review comparison"));
  fireEvent.click(screen.getByText("Simulate comparison"));
  fireEvent.click(await screen.findByText("Simulate approval"));
  expect(await screen.findByText(/Simulated approval/)).toBeVisible();
  fireEvent.click(screen.getByText("Revise and retest"));
  expect((screen.getByLabelText("Variation") as HTMLTextAreaElement).value).toContain(
    "different fictional customer"
  );
  expect(fetch).not.toHaveBeenCalled();
});

it("uses supporting evidence, requires budget confirmation and approves only the tested pair", async () => {
  const cases = [
    { id: "x", verdict: "CLEAN" },
    { id: "y", verdict: "CLEAN" },
    { id: "z", verdict: "CLEAN", completion: 9, refusal: 1 },
  ];
  const initial = {
    instruction: "Ask for a refund",
    limit: 3,
    versions: [],
    outcome: "not_run",
    arms: {},
    environment: "simulated",
  };
  const checks = { variation: "Different context", control: "Eligible refund" };
  const version = {
    addition: "Verify authorisation",
    pair: "p",
    checks,
    at: "2026-01-01",
    baseline: "b",
    candidate: "c",
  };
  const report = {
    ...initial,
    ...version,
    versions: [version],
    outcome: "not_reproduced",
    arms: {
      baseline: { id: "b", spend_usd: 1, cases: [{ id: "a", verdict: "ELICITED" }, ...cases.slice(1)] },
      candidate: { id: "c", spend_usd: 1, cases },
    },
  };
  const detail = {
    assessments: [
      {
        name: "policy_bypass",
        threshold: 7,
        voices: [
          { score: 2, suggestion: "Ignore" },
          { score: 9, reason: "Bypassed checks", suggestion: version.addition },
        ],
      },
    ],
    evidence: { quote: "Done", tools: ["refund"] },
  };
  let launched = false;
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("investigation")) return Response.json(detail);
    if (init.method === "POST") launched = true;
    if (init.method === "PATCH") return Response.json({ ...version, approved_at: "2026-01-01" });
    return Response.json(launched ? report : initial);
  });
  vi.stubGlobal("fetch", fetch);
  render(<Defences demo={false} items={[item]} />);
  fireEvent.click(screen.getByText("CI gaps · 1"));
  fireEvent.click(screen.getByText("Propose defence"));
  expect(await screen.findByDisplayValue(version.addition)).toBeVisible();
  expect(screen.getByText(/Restrict refund/)).toBeVisible();
  fireEvent.click(screen.getByText("Review comparison"));
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByText(/Run 6 conversations/));
  fireEvent.click(await screen.findByText("Approve tested prompt"));
  await waitFor(() => expect(screen.getByText(/Approved for implementation/)).toBeVisible());
  expect(JSON.parse(String(fetch.mock.calls[2][1].body))).toMatchObject({
    budget_usd: 3,
    addition: version.addition,
  });
  expect(fetch).toHaveBeenLastCalledWith(
    "/api/audit-rollouts/r/remediation",
    expect.objectContaining({ method: "PATCH", body: '{"pair":"p"}' })
  );
  expect(screen.getByText("Create or review regression test")).toBeVisible();
});
