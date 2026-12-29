import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ConvNode } from "../../lib/api";
import { TracesExplorer, viewFromParams } from "../TracesExplorer";

vi.mock("next/navigation", () => ({
  usePathname: () => null,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

vi.mock("../../lib/evaluators", async (original) => ({
  ...(await original<typeof import("../../lib/evaluators")>()),
  listEvaluators: async () => [
    { score_name: "tool", name: "Required tool", config: {} },
    { score_name: "style", name: "Style", config: { advisory: true } },
  ],
  getEvaluatorCost: async () => ({ evaluators: {} }),
}));

const conv: ConvNode = {
  thread: "order/123", turns: 2, tokens: 200, cost: 0.05, failing: 1,
  first_input: '{"messages":[{"role":"user","content":"Where is my refund?"}]}',
  last_output: "It will arrive tomorrow.", agent: "shopping", model: "assistant",
  first_ts: "2026-02-11T06:00:10Z", last_ts: "2026-02-11T06:00:15Z", last_trace_id: "tr2",
};

const response = (body: unknown) => ({ ok: true, json: async () => body });

function mount(query = "") {
  window.history.replaceState(null, "", "/traces" + query);
  return render(<TracesExplorer initial={[conv]} initialTotal={1} pageSize={50} hasMore={false}
    initialView={viewFromParams(Object.fromEntries(new URLSearchParams(query)))} />);
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState(null, "", "/traces");
});

it("finds failing turns on demand, keeping original turn numbers and suppressing advisory scores", async () => {
  const fetch = vi.fn(async () => response({ turns: [
    { trace_id: "tr1", failing: 0, verdict: "PASS", scores: [] },
    { trace_id: "tr2", failing: 1, verdict: "FAIL", latency_ms: 400, input: "Check again", scores: [
      { name: "tool", verdict: "FAIL", comment: "The refund tool was never called." },
      { name: "style", verdict: "FAIL", comment: "Too informal" },
    ] },
  ] }));
  vi.stubGlobal("fetch", fetch);
  mount();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
  const row = screen.getByRole("button", { name: /Where is my refund/ });
  fireEvent.click(row);
  expect(await screen.findByText("Required tool")).toBeVisible();
  expect(screen.getByText("The refund tool was never called.")).toBeVisible();
  expect(screen.queryByText("Too informal")).not.toBeInTheDocument();
  expect(screen.getByText("Turn 2")).toHaveAttribute("href", "/traces/tr2?view=conversation");
  expect(screen.getByText("Inspect steps")).toHaveAttribute("href", "/traces/tr2?view=timeline");
  expect(screen.getByText("Evaluations")).toHaveAttribute("href", "/sessions/order%2F123/evals");
  fireEvent.click(row);
  fireEvent.click(row);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith("/api/session?thread=order%2F123");
});

it("combines a pending search with a status change, and copies the filtered URL", async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const fetch = vi.fn(async (url: string) => response(url.includes("count") ? { total: 1 } : [conv]));
  vi.stubGlobal("fetch", fetch);
  mount("?range=7d&agent=shop");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "refund" } });
  fireEvent.click(screen.getByRole("button", { name: "Failing" }));
  await waitFor(() => expect(window.location.search).toBe("?range=7d&agent=shop&filter=failing&q=refund"));
  expect(fetch.mock.calls.some(([url]) => url.includes("failing=true&q=refund"))).toBe(true);
  expect(screen.queryByText("Copy link")).toBeNull();
  fireEvent.click(screen.getByText("Filters"));
  fireEvent.click(screen.getByText("Copy link"));
  expect(writeText).toHaveBeenCalledWith(window.location.href);
  fireEvent.click(screen.getByText("Clear filters"));
  expect(window.location.search).toBe("");
  expect(screen.getByRole("searchbox")).toHaveValue("");
  await screen.findByText("1 conversation");
});

it("restores the full table with custom columns and preserves layout on sorting", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    response(url.includes("count") ? { total: 1 } : url.startsWith("/api/sessions?") ? [conv] : {})));
  mount("?filter=failing&layout=table");
  expect(screen.getByRole("table")).toBeVisible();
  expect(screen.getByText("Add column")).toBeVisible();
  fireEvent.click(screen.getByTitle("Manage columns and step types"));
  expect(screen.getByText("Columns")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Sort conversations"), { target: { value: "duration-desc" } });
  expect(window.location.search).toBe("?sort=duration&order=desc&filter=failing&layout=table");
  await screen.findByText("1 matching");
});

it("distinguishes a failed request from no matching conversations and retries", async () => {
  const fetch = vi.fn(async (url: string) => response(url.includes("count") ? { total: 0 } : []))
    .mockRejectedValueOnce(new Error("offline"));
  vi.stubGlobal("fetch", fetch);
  mount();
  fireEvent.click(screen.getByRole("button", { name: "Multi-turn" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load conversations");
  fireEvent.click(screen.getByText("Try again"));
  expect(await screen.findByText(/No conversations match/)).toBeVisible();
});

it("applies the same combined filters to rows and count and removes individual chips", async () => {
  const fetch = vi.fn(async (url: string) => response(url.includes("count") ? { total: 1 } : [{ ...conv, failing: 0, grade: "ERROR" }]));
  vi.stubGlobal("fetch", fetch);
  mount("?filter=multi");
  fireEvent.click(screen.getByText("Filters"));
  function change(label: string, value: string) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  change("Verdict", "ERROR");
  change("Model", "o1");
  change("Metadata value", "009");
  change("Total cost (USD) Min", "0");
  change("Slowest turn (ms) Max", "500");
  fireEvent.click(screen.getByText("Apply filters"));
  expect(screen.getByRole("alert")).toHaveTextContent("metadata key");
  change("Metadata key", "store");
  fireEvent.click(screen.getByText("Apply filters"));
  await screen.findByText("1 matching");
  const criteria = "grade=ERROR&model=o1&meta_key=store&meta_value=009&max_latency_ms=500&min_cost_usd=0";
  expect(window.location.search).toBe("?filter=multi&" + criteria);
  expect(fetch.mock.calls.filter(([url]) => url.includes("multi=true&" + criteria))).toHaveLength(2);
  expect(screen.getByRole("button", { name: /Where is my refund/ })).toHaveTextContent("Evaluation error");
  fireEvent.click(screen.getByTitle("Remove store = 009"));
  expect(window.location.search).not.toContain("meta_");
  await screen.findByText("1 matching");
});

it("saves and removes named views within a workspace and user scope", () => {
  const query = "?range=7d&grade=UNGRADED&model=o1";
  window.history.replaceState(null, "", "/traces" + query);
  const props = { initial: [], pageSize: 50, hasMore: false, initialView: viewFromParams(Object.fromEntries(new URLSearchParams(query))) };
  const { rerender } = render(<TracesExplorer {...props} searchScope="project-a" />);
  expect(screen.queryByText("Saved searches")).toBeNull();
  fireEvent.click(screen.getByText("Filters"));
  fireEvent.click(screen.getByText("Saved searches"));
  fireEvent.change(screen.getByLabelText("Save the current view"), { target: { value: "Needs review" } });
  fireEvent.click(screen.getByText("Save"));
  expect(screen.getByText("Needs review")).toHaveAttribute("href", "/traces" + query);
  rerender(<TracesExplorer {...props} searchScope="project-b" />);
  expect(screen.queryByText("Needs review")).toBeNull();
  rerender(<TracesExplorer {...props} searchScope="project-a" />);
  fireEvent.click(screen.getByText("Saved searches"));
  fireEvent.click(screen.getByLabelText("Remove saved search Needs review"));
  expect(screen.queryByText("Needs review")).toBeNull();
});
