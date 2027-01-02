import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FocusAgentProvider, useRememberAgent } from "@/app/lib/focusAgent";
import { CommandPalette } from "../CommandPalette";
import { Sidebar } from "../Sidebar";
import { TestTabs } from "../TestTabs";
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
  localStorage.removeItem("tracely.advanced.v1");
  sessionStorage.clear();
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
  it("keeps onboarding and help in the sidebar without a progress request", () => {
    render(<Topbar me={null} />);
    expect(screen.queryByRole("link", {name:/^Setup$|^Tour$/})).toBeNull();
    render(<Sidebar me={null} />);
    fireEvent.click(screen.getByText("Help"));
    expect(screen.getByRole("link", {name:"Product tour"})).toHaveAttribute("href", "/tour");
    expect(screen.getByRole("link", {name:"Documentation"})).toHaveAttribute("target", "_blank");
    fireEvent.click(screen.getByRole("button",{name:"Close panel"}));
    fireEvent.click(screen.getByText("Settings"));
    expect(screen.getByRole("link", { name: "Setup" })).toHaveAttribute("href", "/setup");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("keeps primary links visible and opens the group for the current route", () => {
    localStorage.setItem("tracely.advanced.v1","1");
    const { rerender } = render(<Sidebar me={null} />);
    const petri = screen.getByText("Petri").closest("details");
    const settings = screen.getByText("Settings").closest("details");
    expect(petri).not.toHaveAttribute("open");
    expect(settings).not.toHaveAttribute("open");
    for (const name of ["Assistant", "Home", "Agents"]) {
      expect(screen.getByRole("link", { name }).closest("details")).toBeNull();
    }
    expect(Array.from(document.querySelectorAll("summary"), el => el.textContent)).toEqual([
      "Activity","Petri","Releases","Settings","Help",
    ]);
    fireEvent.click(screen.getByText("Help"));
    expect(screen.getByRole("link",{name:"Guided workflows"})).toHaveAttribute("href","/guide");
    path = "/audits/autopilot";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Online tests");
    path = "/experiments/shadow";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Shadow testing");
    expect(screen.getByText("Releases").closest("details")).toHaveAttribute("open");
    path = "/audits/123/runs/456";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link", { current: "page" })).toHaveTextContent("Offline tests");
    expect(screen.getByText("Petri").closest("details")).toHaveAttribute("open");
    path = "/settings/alerts/new";
    rerender(<Sidebar me={null} />);
    expect(screen.getByRole("link", { current: "page" })).toHaveTextContent("Alerts");
    expect(screen.getByText("Settings").closest("details")).toHaveAttribute("open");
    expect(screen.getByText("Petri").closest("details")).not.toHaveAttribute("open");
  });

  it("defaults to simple and respects mode changes while keeping the active page reachable", () => {
    path = "/audits/playground";
    const view = render(<Sidebar me={null} />);
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Petri");
    expect(document.querySelector("details")).toBeNull();
    expect(screen.getAllByRole("link").map(a=>a.getAttribute("href"))).toEqual([
      "/assistant", "/assistant", "/home", "/reliability", "/traces", "/audits/playground", "/gates",
    ]);
    expect(screen.getByRole("button",{name:"Simple", pressed:true})).toBeVisible();
    expect(screen.queryByText("Near misses")).toBeNull();
    fireEvent.click(screen.getByRole("button",{name:"Advanced"}));
    expect(screen.getByText("Near misses")).toBeInTheDocument();
    const petri = within(screen.getByText("Petri").closest("details")!);
    expect(petri.getAllByRole("link").map(a=>[a.textContent,a.getAttribute("href")])).toEqual([
      ["Offline tests","/audits/playground"],["Online tests","/evaluators"],
    ]);
    expect(localStorage.getItem("tracely.advanced.v1")).toBe("1");
    path = "/datasets";
    view.rerender(<Sidebar me={null}/>);
    fireEvent.click(screen.getByRole("button",{name:"Simple"}));
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Petri");
    expect(screen.queryByText("Near misses")).toBeNull();
  });

  it("lists the tests of each kind as tabs, the specialist ones in advanced mode only", () => {
    path = "/scenarios";
    const view = render(<TestTabs />);
    const tabs = (name:string) => within(screen.getByRole("navigation",{name})).getAllByRole("link").map(a=>a.textContent);
    expect(tabs("Kind of test")).toEqual(["Offline tests","Online tests"]);
    expect(tabs("Offline tests")).toEqual(["Playground","Audits","Verify a fix","Audit findings","Scenarios"]);
    expect(screen.getByRole("link",{current:"page"})).toHaveTextContent("Scenarios");
    view.unmount();
    localStorage.setItem("tracely.advanced.v1","1");
    path = "/evaluators";
    const online = render(<TestTabs />);
    expect(tabs("Online tests")).toEqual(["Evaluators","Autopilot","Judge calibration"]);
    for (path of ["/audits/123","/experiments/shadow","/traces"]) {
      online.rerender(<TestTabs />);
      expect(screen.queryByRole("navigation")).toBeNull();
    }
  });

  it("reveals tools only for the current area and closes the panel on navigation", () => {
    path = "/audits/autopilot";
    render(<Topbar me={null}/>);
    fireEvent.click(screen.getByRole("button", {name:"Petri tools"}));
    const panel = within(screen.getByRole("dialog", {name:"Petri tools"}));
    expect(panel.getByRole("link", {current:"page"})).toHaveTextContent("Online tests");
    expect(panel.queryByText("Trends")).toBeNull();
    fireEvent.click(panel.getByRole("link",{name:"Offline tests"}));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("remembers a selected agent by user and workspace, and clears it on request", () => {
    function SelectAgent(){
      const remember = useRememberAgent();
      return <button onClick={()=>remember({slug:"desk & ops",id:"1"})}>Pick</button>;
    }
    const scoped = (scope:string) => <FocusAgentProvider scope={scope}><SelectAgent/><Sidebar me={null}/></FocusAgentProvider>;
    const view = render(scoped("workspace-a"));
    fireEvent.click(screen.getByText("Pick"));
    const link = (name:string) => screen.getByRole("link",{name});
    expect(link("Petri")).toHaveAttribute("href","/audits/playground?agent=desk+%26+ops");
    expect(link("Agents")).toHaveAttribute("href","/reliability?agent=desk+%26+ops");
    expect(link("Activity")).toHaveAttribute("href","/traces?agent=1");
    expect(link("Releases")).toHaveAttribute("href","/gates?agent=desk+%26+ops");
    expect(link("Home")).toHaveAttribute("href","/home");
    view.rerender(scoped("workspace-b"));
    expect(link("Activity")).toHaveAttribute("href","/traces");
    view.rerender(scoped("workspace-a"));
    expect(link("Activity")).toHaveAttribute("href","/traces?agent=1");
    fireEvent.click(screen.getByRole("button",{name:"Forget selected agent"}));
    expect(link("Activity")).toHaveAttribute("href","/traces");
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
    if (name==="Alerts") fireEvent.click(within(drawer).getByText("Settings"));
    const link = within(drawer).getByRole("link", { current: "page" });
    expect(link).toHaveTextContent(name === "Traces" ? "Activity" : name === "Alerts" ? name : "Petri");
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
    expect(screen.getAllByRole("option")).toHaveLength(8);
    await user.keyboard("{ArrowUp}");
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Guided workflows");
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Assistant");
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
    ["dashboard", "/trends?view=dashboards"],
    ["trends", "/trends"],
    ["red team", "/audits"],
    ["offline", "/audits/playground"],
    ["online", "/evaluators"],
    ["autopilot", "/audits/autopilot"],
    ["guided", "/guide"],
    ["inc-204", "/home?demo=1"],
    ["playground","/audits/playground"],
    ["verify a fix","/audits/verify"],
    ["observability","/traces"],
    ["investigations","/issues"],
    ["benchmark", "/calibration?view=benchmark"],
    ["verify a release", "/reliability?tab=release"],
    ["investigate a failure", "/findings?tab=investigate&autopilot=1"],
    ["ask", "/assistant"],
    ["mcp", "/settings/agents"],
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
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Playground");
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
