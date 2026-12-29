import { existsSync, readdirSync, readFileSync } from "node:fs";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FeatureGuide } from "@/app/(app)/tour/FeatureGuide";
import { TourBar } from "@/app/components/TourBar";
import { primary, secondary } from "@/app/components/workspaceNavigation";
import { chapters, parseTour, stops } from "./tour";

let url = new URL("http://app/trends");
const push = vi.fn((href: string) => { url = new URL(href, "http://app"); });
vi.mock("next/navigation", () => ({
  usePathname: () => url.pathname,
  useSearchParams: () => url.searchParams,
  useRouter: () => ({ push }),
}));
vi.mock("next/link", () => ({
  default: ({ onClick, prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch?: boolean }) =>
    <a {...props} onClick={(e) => { e.preventDefault(); push(props.href!); onClick?.(e); }} />,
}));

const bar = () => within(screen.getByRole("region", { name: "Product tour" }));
const click = (name: RegExp) => fireEvent.click(bar().getByRole("link", { name }));

beforeEach(() => {
  localStorage.clear();
  push.mockClear();
  url = new URL("http://app/trends");
});

describe("Tour content", () => {
  it("covers every sidebar destination and links only to screens that exist", () => {
    expect(new Set(stops.map((s) => s.id)).size).toBe(stops.length);
    const paths = stops.map((s) => s.href.split(/[?#]/)[0]);
    for (const { href } of [...primary, ...secondary.flatMap((g) => g.items)]) {
      if (href !== "/tour") expect(paths).toContain(href);
    }
    for (const path of paths) {
      const dynamic = path.replace(/^\/reliability\/(chaos|metamorphic)$/, "/reliability/[study]");
      expect(existsSync(`app/(app)${dynamic}/page.tsx`), path).toBe(true);
    }
  });

  it("covers every product guide and links only to docs sections that exist", () => {
    const docs = "../docs/pages";
    // Chapters of a guide the tour already opens: campaigns and variations under Adaptive testing.
    const covered = ["index", "audits-reference", "adaptive", "campaigns", ...stops.map((s) => s.docs.split("#")[0].replace("/product/", ""))];
    for (const file of readdirSync(`${docs}/product`)) {
      if (file.endsWith(".mdx")) expect(covered).toContain(file.replace(".mdx", ""));
    }
    for (const { docs: link } of stops) {
      const [path, anchor] = link.split("#");
      const file = [`${docs}${path}.mdx`, `${docs}${path}/index.mdx`].find((f) => existsSync(f));
      expect(file, link).toBeDefined();
      if (!anchor) continue;
      const slugs = [...readFileSync(file!, "utf8").matchAll(/^#+ (.+)$/gm)]
        .map(([, h]) => h.toLowerCase().replace(/[^\w\s-]/g, "").trim().replace(/\s/g, "-"));
      expect(slugs, link).toContain(anchor);
    }
  });
});

describe("Tour", () => {
  it("starts, explains each screen, resumes after an exit and can be redone", () => {
    const { unmount } = render(<><FeatureGuide user="u1" /><TourBar user="u1" /></>);
    expect(screen.queryByRole("region", { name: "Product tour" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Restart tour" })).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: /Start the tour/ }));
    expect(push).toHaveBeenLastCalledWith(stops[0].href);
    expect(bar().getByRole("heading", { name: stops[0].title })).toBeVisible();
    expect(bar().queryByRole("link", { name: /Back/ })).toBeNull();
    click(/^Next/);
    expect(push).toHaveBeenLastCalledWith(stops[1].href);
    expect(bar().getByText(stops[1].what)).toBeVisible();
    fireEvent.click(bar().getByRole("button", { name: /Exit/ }));
    expect(screen.queryByRole("region", { name: "Product tour" })).toBeNull();
    unmount();

    render(<><FeatureGuide user="u1" /><TourBar user="u1" /></>);
    expect(screen.getByRole("link", { name: /Continue/ })).toHaveTextContent(stops[2].title);
    fireEvent.click(screen.getByRole("button", { name: "Restart tour" }));
    expect(push).toHaveBeenLastCalledWith(stops[0].href);
    expect(bar().getByRole("heading", { name: stops[0].title })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent(`1 of ${stops.length} features seen`);
  });

  it("skips chapters, finds its way back and finishes", () => {
    const { rerender } = render(<><FeatureGuide user="u1" /><TourBar user="u1" /></>);
    fireEvent.click(screen.getByRole("link", { name: "Traces and conversations" }));
    click(/^Skip chapter/);
    expect(push).toHaveBeenLastCalledWith(chapters[2].stops[0].href);
    expect(bar().queryByRole("link", { name: /^Return/ })).toBeNull();
    url = new URL("http://app/issues");
    rerender(<TourBar user="u1" />);
    click(/^Return to Evaluators/);
    expect(push).toHaveBeenLastCalledWith("/evaluators");

    localStorage.setItem("tracely.tour.v1:u1", JSON.stringify({ at: stops.at(-1)!.id, seen: stops.map((s) => s.id) }));
    rerender(<><FeatureGuide user="u1" /><TourBar user="u1" /></>);
    fireEvent.click(bar().getByRole("button", { name: "Finish tour" }));
    expect(push).toHaveBeenLastCalledWith("/tour");
    expect(screen.getByRole("status")).toHaveTextContent(`You’ve seen all ${stops.length} features`);
    expect(screen.getByRole("button", { name: "Restart tour" })).toBeVisible();
  });

  it("keeps people apart and survives damaged or outdated progress", () => {
    localStorage.setItem("tracely.tour.v1:u1", JSON.stringify({ at: "traces", seen: ["traces"] }));
    render(<TourBar user="u2" />);
    expect(screen.queryByRole("region")).toBeNull();
    expect(parseTour("{")).toEqual({ at: null, seen: [] });
    expect(parseTour('{"at":"gone","seen":["gone","traces","traces"]}')).toEqual({ at: null, seen: ["traces"] });
  });
});
