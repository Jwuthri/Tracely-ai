import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { Rows } from "./Rows";
import { DetailView } from "./[id]/DetailView";
import type { Detail, Issue } from "./types";

vi.mock("next/navigation", () => ({ usePathname: () => null, useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }) }));

const issue: Issue = {
  id: "i",
  label: "Refund blocked",
  agent: "support",
  severity: "high",
  taxonomy: "tool error",
  owner: "Alex",
  tags: ["open", "regressed"],
  last: "2026-01-01T12:00:00Z",
  count: 3,
  total: 10,
  users: 2,
  today: 3,
  prior: 0,
  reach: 0.02,
  affected: 2,
  population: 100,
  impact: 0.3,
  buckets: [1, 2],
};
const detail: Detail = {
  ...issue,
  status: "OPEN",
  first_seen_at: null,
  last_seen_at: null,
  signature: "tool refund",
  candidate_case_id: null,
  triage: {},
  recurrence: null,
  owners: {},
  targets: [],
  cases: [],
  coverage: {},
  members: ["private order", "private order", "cancel my reservation"].map((input, i) => ({
    input,
    trace_id: "t" + i,
    is_medoid: i === 0,
    summary: "Refund denied",
  })),
  comparison: {
    failure: "t0",
    success: "good",
    env: "prod",
    difference: 0,
    failing: [{ kind: "TOOL", id: "a", name: "refund", message: "HTTP 401", error: true, model: "" }],
    passing: [{ kind: "TOOL", id: "b", name: "refund", message: "", error: false, model: "" }],
  },
};

afterEach(() => vi.unstubAllGlobals());

it("keeps failure share separate from production reach and supports keyboard selection", async () => {
  const user = userEvent.setup();
  render(<Rows items={[issue]} days={7} />);
  expect(screen.getByText("30.0% share")).toBeVisible();
  expect(screen.getByText("2 / 100")).toBeVisible();
  expect(screen.getByRole("link", { name: issue.label })).toHaveAttribute("href", "/issues/i");
  screen.getByLabelText("Select all issues on this page").focus();
  await user.keyboard(" ");
  expect(screen.getByRole("button", { name: "Delete" })).toBeVisible();
});

it("shows first differing call and records distinct example inputs", async () => {
  const user = userEvent.setup();
  const request = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ id: "i" }) });
  vi.stubGlobal("fetch", request);
  render(<DetailView issue={detail} offset={0} />);
  expect(screen.getByText(/First difference at step 1/)).toBeVisible();
  expect(screen.getByText("HTTP 401")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Select 2 varied inputs" }));
  await user.click(screen.getByRole("button", { name: "Add to regression suite (2)" }));
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({
    id: "i",
    action: "cover",
    value: "",
    traces: ["t0", "t2"],
  });
});

it("produces a review link with evidence and excludes customer input", async () => {
  const user = userEvent.setup();
  render(<DetailView issue={detail} offset={0} />);
  await user.click(screen.getByText(/Draft GitHub issue/));
  await user.type(screen.getByLabelText("GitHub repository"), "example/support");
  const href = screen.getByRole("link", { name: /Review draft/ }).getAttribute("href")!;
  const url = new URL(href);
  expect(url.origin + url.pathname).toEqual("https://github.com/example/support/issues/new");
  expect(url.searchParams.get("body")).toContain("/traces/good");
  expect(url.searchParams.get("body")).not.toContain("private order");
});
