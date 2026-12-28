import { afterEach, expect, it, vi } from "vitest";
import { getCaseForTrace, getSession } from "./api";
import { loadConversation } from "./conversation";

vi.mock("./api", () => ({
  getSession: vi.fn(),
  getTrace: async () => ({ spans: [] }),
  getCaseForTrace: vi.fn(),
}));
afterEach(() => vi.clearAllMocks());

const load = async (failing: string[], cases: Record<string, string>) => {
  vi.mocked(getSession).mockResolvedValue({
    turns: ["a", "b", "c"].map((id) => ({ trace_id: id, scores: [], failing: 0, verdict: failing.includes(id) ? "FAIL" : "PASS" })),
    scores: [],
  } as never);
  vi.mocked(getCaseForTrace).mockImplementation(async (id) => (cases[id] ? { id: cases[id] } : null) as never);
  return (await loadConversation("t")).regression;
};

it("offers the first failing turn that is not a regression case yet", async () => {
  expect(await load([], {})).toEqual({ caseId: undefined });
  expect(getCaseForTrace).not.toHaveBeenCalled();
  expect(await load(["b", "c"], {})).toEqual({ traceId: "b" });
  expect(await load(["b", "c"], { b: "case-b" })).toEqual({ traceId: "c" });
  expect(await load(["b", "c"], { b: "case-b", c: "case-c" })).toEqual({ caseId: "case-b" });
});
