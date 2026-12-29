import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GuidePicker } from "@/app/(app)/guide/GuidePicker";
import { GuideSession } from "./GuideSession";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { workflows } from "@/app/lib/workflows";

let url = new URL("http://test/guide");
vi.mock("next/navigation", () => ({
  usePathname: () => url.pathname,
  useSearchParams: () => url.searchParams,
}));
vi.mock("next/link", () => ({
  default: ({ onClick, prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch?: boolean }) =>
    <a {...props} onClick={e=>{e.preventDefault(); onClick?.(e); url=new URL(props.href!, "http://test");}}/>,
}));

function shell(project="one") {
  return <GuideSession key={project} user="reader" project={project}>
    {url.pathname==="/guide" && <GuidePicker demo={url.searchParams.get("demo")==="1"}/>}
  </GuideSession>;
}

beforeEach(()=>{
  sessionStorage.clear();
  localStorage.clear();
  url = new URL(incidentDemo.guide, "http://test");
  vi.stubGlobal("fetch",vi.fn());
});
afterEach(()=>vi.unstubAllGlobals());

it.each([true,false])("keeps all guide links in the right data mode, demo=%s", demo=>{
  for (const guide of workflows(demo)) {
    url = new URL(demo?incidentDemo.guide:"/guide","http://test");
    const view=render(shell());
    fireEvent.click(screen.getByRole("link",{name:"Start guide · "+guide.title}));
    for (const [i,step] of guide.steps.entries()) {
      view.rerender(shell());
      expect(url.searchParams.get("demo")==="1").toBe(demo);
      const region=screen.getByRole("complementary",{name:"Task guide"});
      expect(region).toHaveTextContent(step.hint);
      fireEvent.click(screen.getByRole("link",{name:i+1===guide.steps.length?"Finish guide":/^Next ·/}));
    }
    expect(url.pathname).toBe("/guide");
    view.unmount();
  }
  expect(fetch).not.toHaveBeenCalled();
});

it("tracks ordinary navigation, isolates projects and ends on request",()=>{
  const view=render(shell());
  fireEvent.click(screen.getByRole("link",{name:/Understand a failure/}));
  url=new URL(incidentDemo.replay,"http://test");
  view.rerender(shell());
  expect(screen.getByText(/2 of 4/)).toBeVisible();
  view.rerender(shell("other"));
  expect(screen.queryByText(/2 of 4/)).toBeNull();
  view.rerender(shell());
  fireEvent.click(screen.getByText("Exit guide"));
  expect(screen.queryByText(/2 of 4/)).toBeNull();
});

it("searches all descriptions, persists advanced shortcuts and pauses the product tour on start",()=>{
  localStorage.setItem("tracely.tour.v1:reader",JSON.stringify({at:"trends",seen:["trends"]}));
  const view=render(shell());
  fireEvent.change(screen.getByRole("searchbox"),{target:{value:"IDEMPOTENCY"}});
  expect(screen.getByText("Payment key")).toBeVisible();
  expect(screen.queryByText("Trace")).toBeNull();
  fireEvent.click(screen.getByLabelText("Advanced mode"));
  view.unmount();
  const next=render(shell());
  expect(screen.getByLabelText("Advanced mode")).toBeChecked();
  fireEvent.click(screen.getByRole("link",{name:"Compare timelines"}));
  next.rerender(shell());
  expect(screen.getByText(/2 of 4/)).toBeVisible();
  expect(JSON.parse(localStorage.getItem("tracely.tour.v1:reader")!)).toEqual({at:null,seen:["trends"]});
});

it("retains a selected agent when opening workspace activity without storing the name",()=>{
  url=new URL("http://test/guide");
  const view=render(shell());
  fireEvent.click(screen.getByRole("link",{name:/Monitor my agents/}));
  url.searchParams.set("agent","desk & team");
  view.rerender(shell());
  fireEvent.click(screen.getByRole("link",{name:/Next · Review activity/}));
  expect(url.searchParams.get("agent")).toBe("desk & team");
  expect(JSON.stringify(sessionStorage)).not.toContain("desk");
});
