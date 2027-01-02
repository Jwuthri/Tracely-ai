import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AddColumnModal } from "@/app/components/AddColumnModal";
import type { EvaluatorDef } from "@/app/lib/evaluators";

// Real lib/evaluators over a stubbed fetch, so the requests asserted here are the ones sent.
type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[];
let available: boolean;
let testReply: { status: number; body: unknown };

const NO_SANDBOX = "Code evaluators can't run on this deployment.";

beforeEach(() => {
  calls = [];
  available = true;
  testReply = { status: 200, body: { rows: [] } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    calls.push({ url, method: init?.method ?? "GET", body });
    const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
    if (url === "/api/evaluators/code") return json({ available, detail: available ? "" : NO_SANDBOX });
    if (url === "/api/evaluators/code/test") return json(testReply.body, testReply.status);
    if (url === "/api/evaluators/models") return json({ default: "", models: [] });
    if (url === "/api/evaluators" && init?.method === "POST") return json({ id: "e1", ...body });
    if (url.startsWith("/api/evaluators")) return json([]);
    return json({});
  }));
});

const saved = () => calls.find((c) => c.url === "/api/evaluators" && c.method === "POST")?.body;
const codeBox = () => screen.getByLabelText("Python") as HTMLTextAreaElement;

function open() {
  render(<AddColumnModal open onClose={vi.fn()} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByText("Python"));
}

describe("Python checks", () => {
  it("saves the code with no judge settings", async () => {
    open();
    fireEvent.change(screen.getByLabelText("Metric Name"), { target: { value: "Not empty" } });
    fireEvent.change(codeBox(), { target: { value: "def evaluate(item):\n    return 0.4\n" } });
    fireEvent.change(screen.getByLabelText(/Pass threshold/), { target: { value: "0.5" } });
    fireEvent.click(screen.getByText("Create Column"));
    await waitFor(() => expect(saved()).toBeTruthy());
    expect(saved()).toMatchObject({
      kind: "code", level: "AGENT_RUN", enabled: true,
      config: { code: "def evaluate(item):\n    return 0.4\n", threshold: 0.5 },
    });
    expect(Object.keys(saved()!.config as object).sort()).toEqual(["code", "threshold"]);
  });

  it("refuses code without the function before calling anything", () => {
    open();
    fireEvent.change(screen.getByLabelText("Metric Name"), { target: { value: "x" } });
    fireEvent.change(codeBox(), { target: { value: "print('hi')" } });
    fireEvent.click(screen.getByText("Create Column"));
    expect(screen.getByText("Define a function named evaluate(item).")).toBeTruthy();
    expect(saved()).toBeUndefined();
  });

  it("the untouched example follows the level, an edited one stays", () => {
    open();
    fireEvent.click(screen.getByText("Conversation"));
    expect(codeBox().value).toContain('item["turns"]');
    fireEvent.change(codeBox(), { target: { value: "def evaluate(item):\n    return True" } });
    fireEvent.click(screen.getByText("Step"));
    expect(codeBox().value).toBe("def evaluate(item):\n    return True");
  });

  it("a test run shows the result, the error and the time, and saves nothing", async () => {
    const row = { trace_id: "t1", thread_id: "c1", span_id: "", item: '{"output": "hi"}', value: null };
    testReply.body = { rows: [
      { ...row, label: "Where is my order?", verdict: "FAIL", comment: "no answer", error: false, ms: 12.4 },
      { ...row, label: "Second", verdict: "ERROR", comment: "Not graded: KeyError: 'x' (line 2)", error: true, ms: 5004 },
    ] };
    open();
    fireEvent.click(screen.getByText("Test on recent traces"));
    await screen.findByText("no answer");
    expect(screen.getByText("FAIL")).toBeTruthy();
    expect(screen.getByText("12 ms")).toBeTruthy();
    expect(screen.getByText("ERROR")).toBeTruthy();
    expect(screen.getByText("Not graded: KeyError: 'x' (line 2)")).toBeTruthy();
    expect(screen.getByText("5.0 s")).toBeTruthy();
    expect(saved()).toBeUndefined();
    // results belong to the code that produced them
    fireEvent.change(codeBox(), { target: { value: "def evaluate(item):\n    return False" } });
    expect(screen.queryByText("no answer")).toBeNull();
  });

  it("shows why a test could not run", async () => {
    testReply = { status: 504, body: { detail: "The worker is busy. Try again in a moment." } };
    open();
    fireEvent.click(screen.getByText("Test on recent traces"));
    expect(await screen.findByText("The worker is busy. Try again in a moment.")).toBeTruthy();
  });

  it("without a sandbox it says so, offers no test, and saves switched off", async () => {
    available = false;
    open();
    expect((await screen.findByRole("alert")).textContent).toContain(NO_SANDBOX);
    expect(screen.queryByText("Test on recent traces")).toBeNull();
    expect((screen.getByLabelText("Run automatically on new traces") as HTMLInputElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Metric Name"), { target: { value: "Later" } });
    fireEvent.click(screen.getByText("Create Column"));
    await waitFor(() => expect(saved()).toMatchObject({ kind: "code", enabled: false }));
  });

  it("editing keeps the advisory setting the form does not show", async () => {
    const editing = {
      id: "e9", revision: 2, name: "Mine", description: "", kind: "code", score_name: "mine", level: "AGENT_RUN",
      enabled: true, config: { code: "def evaluate(item):\n    return True", advisory: true },
    } as unknown as EvaluatorDef;
    render(<AddColumnModal open editing={editing} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByText("Save Changes"));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.url).toBe("/api/evaluators/e9");
    expect(patch.body.config).toEqual({ code: "def evaluate(item):\n    return True", advisory: true });
  });
});
