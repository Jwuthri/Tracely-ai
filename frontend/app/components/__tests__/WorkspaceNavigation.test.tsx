import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CommandPalette } from "../CommandPalette";
import { Sidebar } from "../Sidebar";
import { Topbar } from "../Topbar";

let path = "/trends";
const push = vi.fn();
vi.mock("next/navigation", () => ({ usePathname: () => path, useRouter: () => ({ push }) }));
vi.mock("next/link", () => ({
  default: ({ onNavigate, ...props }: React.ComponentProps<"a"> & { onNavigate?: () => void }) =>
    <a {...props} onClick={(e) => { e.preventDefault(); onNavigate?.(); }} />,
}));
vi.mock("../AccountMenu", () => ({ AccountMenu: () => null }));

beforeEach(() => {
  path = "/trends";
  push.mockClear();
  // jsdom doesn't implement the native dialog methods or close event.
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent(new Event("close"));
  };
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Workspace navigation", () => {
  it("opens setup directly from the topbar without a progress request", () => {
    render(<Topbar me={null} />);
    expect(screen.getByRole("link", { name: "Setup" })).toHaveAttribute("href", "/setup");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("keeps primary links visible and opens the group for the current route", () => {
    const { rerender } = render(<Sidebar me={null} />);
    const petri = screen.getByText("Petri").closest("details");
    const settings = screen.getByText("Settings").closest("details");
    expect(petri).not.toHaveAttribute("open");
    expect(settings).not.toHaveAttribute("open");
    for (const name of ["Dashboard", "Agents", "Guided workflows"]) {
      expect(screen.getByRole("link", { name }).closest("details")).toBeNull();
    }
    expect(Array.from(document.querySelectorAll("summary"), el => el.textContent)).toEqual([
      "Observability","Investigations","Petri","Testing","Releases","Settings",
    ]);
    expect(screen.getByRole("link",{name:"Guided workflows"})).toHaveAttribute("href","/guide");
    path = "/audits/autopilot";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Autopilot");
    path = "/experiments/shadow";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Shadow testing");
    expect(screen.getByText("Releases").closest("details")).toHaveAttribute("open");
    path = "/audits/123/runs/456";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link", { current: "page" })).toHaveTextContent("Audits");
    expect(screen.getByText("Petri").closest("details")).toHaveAttribute("open");
    path = "/settings/alerts/new";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link", { current: "page" })).toHaveTextContent("Alerts");
    expect(screen.getByText("Settings").closest("details")).toHaveAttribute("open");
    expect(screen.getByText("Petri").closest("details")).not.toHaveAttribute("open");
  });

  it.each([
    ["/sessions/order%2F123/evals", "Traces", "/traces", "/sessions/order%2F123", "Evaluations"],
    ["/audits/123/runs/456", "Audits", "/audits", "/audits/123", "456"],
    ["/settings/alerts/new", "Alerts", "/settings/alerts", null, "New alert"],
  ])("links only to real ancestors on %s and closes the mobile drawer on navigation", (url, name, root, parent, label) => {
    path = url;
    render(<Topbar me={null} />);
    const crumbs = within(screen.getByRole("navigation", { name: "Breadcrumb" }));
    expect(crumbs.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(parent ? [root, parent] : [root]);
    expect(crumbs.getByText(label)).toHaveAttribute("aria-current", "page");
    const open = screen.getByRole("button", { name: "Open navigation" });
    fireEvent.click(open);
    const drawer = screen.getByRole("dialog", { name: "Navigation" });
    const link = within(drawer).getByRole("link", { current: "page" });
    expect(link).toHaveTextContent(name);
    fireEvent.click(link);
    expect(open).toHaveAttribute("aria-expanded", "false");
    expect(drawer).not.toHaveAttribute("open");
  });
});

describe("Workspace search", () => {
  it("opens from the topbar, finds hidden destinations immediately and wraps keyboard selection", async () => {
    const user = userEvent.setup();
    render(<><Topbar me={null} /><CommandPalette /></>);
    await user.click(screen.getByRole("button", { name: "Search workspace" }));
    const input = screen.getByRole("combobox");
    expect(input).toHaveFocus();
    expect(screen.getAllByRole("option")).toHaveLength(9);
    await user.keyboard("{ArrowUp}");
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Setup");
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Dashboard");
    await user.keyboard("llm{Enter}");
    expect(push).toHaveBeenCalledWith("/settings/api-keys");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("shows the full page catalog when advanced mode is enabled", () => {
    localStorage.setItem("tracely.advanced.v1", "1");
    try {
      render(<CommandPalette />);
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      expect(screen.getByRole("option", { name: /Judge calibration/ })).toBeVisible();
      expect(screen.getByRole("option", { name: /Autopilot/ })).toBeVisible();
    } finally {
      localStorage.removeItem("tracely.advanced.v1");
    }
  });

  it.each([
    ["dashboard", "/trends"],
    ["trends", "/trends"],
    ["red team", "/audits"],
    ["autopilot", "/audits/autopilot"],
    ["guided", "/guide"],
    ["inc-204", "/guide?demo=1"],
    ["benchmark", "/calibration?view=benchmark"],
    ["verify a release", "/reliability?tab=release"],
    ["investigate a failure", "/findings?tab=investigate&autopilot=1"],
    ["reliability", "/reliability"],
    ["command center", "/assurance"],
    ["policy", "/assurance?tab=policy"],
    ["world", "/assurance?tab=world"],
    ["adaptive", "/assurance?tab=adaptive"],
    ["quickstart", "/setup"],
    ["diagnostics", "/settings/ingestion"],
    ["versions", "/trends?view=compare&mode=versions"],
    ["demo", "/demo"],
  ])("finds %s by keyboard", (query, url) => {
    render(<CommandPalette />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: query } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(push).toHaveBeenCalledWith(url);
  });

  it("resets on Escape and supports both Ctrl+K and Cmd+K", () => {
    render(<CommandPalette />);
    fireEvent.keyDown(window, { key: "K", ctrlKey: true });
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "judge" } });
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Judge calibration");
    fireEvent.change(input, { target: { value: "petri" } });
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Audits");
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(screen.getByRole("combobox")).toHaveValue("");
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps page matches alongside records and ignores late responses", async () => {
    vi.useFakeTimers();
    let finish!: (r: Response) => void;
    vi.mocked(fetch)
      .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValueOnce(Response.json([{ type: "case", label: "Test case", sub: "ready", href: "/cases/7" }]));
    render(<CommandPalette />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "old" } });
    await act(() => vi.advanceTimersByTimeAsync(160));
    fireEvent.change(input, { target: { value: " case " } });
    await act(() => vi.advanceTimersByTimeAsync(160));
    expect(fetch).toHaveBeenLastCalledWith("/api/search?q=case", expect.anything());
    await act(async () => finish(Response.json([{ type: "case", label: "Old", href: "/cases/1" }])));
    expect(screen.getAllByRole("option")).toHaveLength(2);
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Regression cases");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { selected: true }).id);
    fireEvent.keyDown(input, { key: "Enter" });
    expect(push).toHaveBeenCalledWith("/cases/7");
  });

  it("keeps navigation usable even when record search fails", async () => {
    vi.useFakeTimers();
    vi.mocked(fetch).mockResolvedValue(Response.json({ detail: "unavailable" }, { status: 503 }));
    render(<CommandPalette />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "scenarios" } });
    await act(() => vi.advanceTimersByTimeAsync(160));
    expect(screen.getByRole("status")).toHaveTextContent("Couldn’t search records");
    fireEvent.click(screen.getByRole("option"));
    expect(push).toHaveBeenCalledWith("/scenarios");
  });
});
