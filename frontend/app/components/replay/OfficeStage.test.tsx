import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OfficeStage } from "./OfficeStage";

const replay = {
  actors: [
    { id: "root", name: "Router", kind: "agent", parent: "", depth: 0, events: 3, errors: 1 },
    { id: "child", name: "Orders", kind: "subagent", parent: "root", depth: 1, events: 1, errors: 0 },
  ],
  events: [
    { t_ms: 0, dur_ms: 4000, actor: "root", kind: "turn", tokens: 500, container: true },
    { t_ms: 0, dur_ms: 900, actor: "root", kind: "llm", detail: "Looking up the order", model: "Local", tokens: 40 },
    { t_ms: 1200, dur_ms: 1000, actor: "child", kind: "skill", station: "library", name: "fulfilment", detail: "Read rules" },
    { t_ms: 3100, dur_ms: 900, actor: "root", kind: "tool", station: "computer", name: "find_order", status: "error", detail: "Order missing" },
  ].map((e, i) => ({ trace_id: "trace-1", span_id: String(i), status: "ok", name: "work", type: "STEP", ...e })),
  declared: [{ name: "Router", tools: [{ name: "cancel_order", description: "Cancel a pending order" }] }],
  duration_ms: 4000,
};

function fixtures(data: unknown = replay, ok = true) {
  const fetch = vi.fn(async (url: string) => url.endsWith("ui-prefs")
    ? { ok: true, json: async () => ({ prefs: {} }) }
    : { ok, json: async () => data });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("Fleet replay", () => {
  it("starts paused with reduced motion and keeps the clock, transcript and agent details usable", async () => {
    const pref = window.matchMedia("");
    vi.spyOn(window, "matchMedia").mockReturnValue({ ...pref, matches: true });
    vi.stubGlobal("WebGL2RenderingContext", class {});
    const fetch = fixtures();
    render(<OfficeStage threadId="order/1" verdict="FAIL" />);
    await screen.findByText("Reduced motion");
    expect(fetch).toHaveBeenCalledWith("/api/session-replay?thread=order%2F1", { cache: "no-store" });
    expect(screen.queryByRole("button", { name: "3D office" })).toBeNull();
    expect(screen.getByRole("button", { name: "Play" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "2×" }));
    expect(screen.getByRole("button", { name: "2×" })).toHaveAttribute("aria-pressed", "true");
    const slider = screen.getByRole("slider", { name: "Seek replay" });
    fireEvent.change(slider, { target: { value: 1950 } });
    expect(screen.getByRole("status")).toHaveTextContent("find_order failed");
    expect(screen.getByText("40 tok")).toBeInTheDocument();
    const panel = within(screen.getByRole("complementary"));
    fireEvent.click(panel.getByText("Router"));
    expect(panel.getByText("Local")).toBeInTheDocument();
    fireEvent.change(slider, { target: { value: slider.getAttribute("max") } });
    expect(screen.getByRole("link", { name: "Evals FAIL →" })).toHaveAttribute("href", "/sessions/order%2F1/evals");
    fireEvent.click(screen.getByTitle("jump to this turn"));
    expect(slider).toHaveValue("0");
    expect(screen.queryByText("40 tok")).toBeNull();
  });

  it("supports station inspection without WebGL and keeps shared links token-scoped", async () => {
    const fetch = fixtures();
    render(<OfficeStage threadId="private" shared src="/api/share/example/replay" verdict="FAIL" />);
    await screen.findByText("3D unavailable");
    expect(fetch).toHaveBeenCalledWith("/api/share/example/replay", { cache: "no-store" });
    expect(fetch).not.toHaveBeenCalledWith(expect.stringContaining("session-replay"), expect.anything());
    const panel = within(screen.getByRole("complementary"));
    fireEvent.click(panel.getByText("cancel_order"));
    expect(panel.getByText("never in this conversation")).toBeInTheDocument();
    fireEvent.click(panel.getByRole("button", { name: "Close details" }));
    fireEvent.click(panel.getByText("fulfilment"));
    expect(panel.getByText("Read rules")).toBeInTheDocument();
    const slider = screen.getByRole("slider");
    fireEvent.change(slider, { target: { value: slider.getAttribute("max") } });
    expect(screen.getByText("Evals FAIL")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("can recover from a filter that hides every span", async () => {
    fixtures();
    localStorage.setItem("tracely.traceTable.prefs", JSON.stringify({ hiddenTypes: ["STEP"] }));
    render(<OfficeStage threadId="filtered" />);
    fireEvent.click(await screen.findByText(/All steps hidden/));
    expect(await screen.findByRole("slider")).toBeInTheDocument();
  });

  it.each([[true, "The office is empty"], [false, "Couldn't load the conversation"]] as const)(
    "distinguishes empty data from a failed request (ok=%s)", async (ok, text) => {
      fixtures({ events: [] }, ok);
      render(<OfficeStage threadId="empty" />);
      expect(await screen.findByText(text)).toBeInTheDocument();
    });
});
