import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { Fix } from "../types";
import { FixPanel } from "./FixPanel";

const base: Fix = { repository: { repo: "acme/shop", path: "agents" }, has_key: true, cases: 2, proposal: null };
const ready: Fix = {
  ...base,
  proposal: {
    id: "p1", status: "READY", error: "", repo: "acme/shop", base_sha: "abcdef1234", diagnosis: "No retry.",
    diff: "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-R = 0\n+R = 2\n", evidence: { traces: ["t1"], files: ["x.py"] },
    created_at: "2026-01-01T00:00:00Z", pull_request: null,
  },
};
const opened = (gate: NonNullable<NonNullable<Fix["proposal"]>["pull_request"]>["gate"]): Fix => ({
  ...ready,
  proposal: {
    ...ready.proposal!, status: "OPENED",
    pull_request: { number: 7, state: "draft", url: "https://github.com/acme/shop/pull/7", commit: "1234567890", gate },
  },
});
const serve = (body: unknown, ok = true) => {
  const request = vi.fn().mockResolvedValue({ ok, json: async () => body });
  vi.stubGlobal("fetch", request);
  return request;
};

afterEach(() => vi.unstubAllGlobals());

it("says what is missing and where source files go before asking", () => {
  const { rerender } = render(<FixPanel issue="i" initial={{ ...base, repository: null }} />);
  expect(screen.getByRole("link", { name: /connect its repository/ })).toHaveAttribute("href", "/settings/github");
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<FixPanel key="2" issue="i" initial={{ ...base, has_key: false }} />);
  expect(screen.getByRole("link", { name: /Add a key/ })).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<FixPanel key="3" issue="i" initial={base} />);
  expect(screen.getByText(/to your model provider through OpenRouter/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Propose a fix" })).toBeEnabled();
});

it("opens a pull request only from the reviewed diff", async () => {
  const request = serve(opened(null));
  render(<FixPanel issue="i" initial={ready} />);
  expect(screen.getByText("+R = 2")).toBeVisible();
  expect(screen.getByText(/Not tested yet/)).toBeVisible();
  expect(request).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Open draft pull request" }));
  expect(request.mock.calls[0]).toEqual(["/api/issues/i/fix/p1/pull-request", expect.objectContaining({ method: "POST" })]);
  expect(await screen.findByRole("link", { name: /Pull request #7/ })).toHaveAttribute("href", "https://github.com/acme/shop/pull/7");
  expect(screen.getByText(/Not verified yet/)).toBeVisible();
});

it.each([
  [{ id: "g", status: "PASS", cases: 0, passed: 0, verified: false }, /^Not verified: this run has not tested/, false],
  [{ id: "g", status: "FAIL", cases: 1, passed: 0, verified: false }, /^Not verified on 1234567: 0 of 2/, false],
  [{ id: "g", status: "PASS", cases: 1, passed: 1, verified: false }, /^Not verified on 1234567: 1 of 2 regression cases passed/, false],
  [{ id: "g", status: "PASS", cases: 2, passed: 2, verified: true }, /^Verified: this issue’s regression cases passed/, true],
])("claims a fix is verified only on the gate's word", async (gate, text, verified) => {
  const request = serve(opened(gate));
  render(<FixPanel issue="i" initial={opened(gate)} />);
  await vi.waitFor(() => expect(request).toHaveBeenCalledWith("/api/issues/i/fix/refresh", expect.anything()));
  const says = (t: RegExp) => screen.queryAllByText((_, el) => el?.tagName === "P" && t.test((el.textContent ?? "").replace(/^CI gate.*?↗ /, "")));
  expect(says(text)).toHaveLength(1);
  expect(says(/^Verified/).length > 0).toBe(verified);
});

it("offers a way out when the pull request can't be reached", async () => {
  const request = serve({ detail: "GitHub can't find this." }, false);
  vi.stubGlobal("confirm", () => true);
  render(<FixPanel issue="i" initial={opened(null)} />);
  const stop = await screen.findByRole("button", { name: "Stop following this pull request" });
  expect(screen.queryByRole("button", { name: /Propose/ })).toBeNull();
  const gone = opened(null);
  gone.proposal!.pull_request!.state = "untracked";
  request.mockResolvedValue({ ok: true, json: async () => gone });
  await userEvent.click(stop);
  expect(request).toHaveBeenCalledWith("/api/issues/i/fix/p1/untrack", expect.objectContaining({ method: "POST" }));
  expect(await screen.findByRole("button", { name: "Propose another fix" })).toBeEnabled();
  expect(screen.queryByRole("button", { name: /Stop following/ })).toBeNull();
});
