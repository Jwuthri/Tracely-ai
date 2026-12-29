import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { getClusters, type FailureCluster } from "@/app/lib/api";
import ClustersPage from "./page";

vi.mock("next/navigation", () => ({ usePathname: () => null, useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/app/lib/api", () => ({
  getClusters: vi.fn(), getLlmKeyConfigured: async () => true, PAGE_SIZE: 25,
}));

const example: FailureCluster = {
  id: "a", label: "Tool timeout", taxonomy: "execution", agent: "support", count: 10, status: "OPEN",
  severity: "", first_seen_at: null, last_seen_at: null, candidate_case_id: null, signature: "",
};
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("ranks beyond the first API batch, shows exact evidence and exposes sort direction", async () => {
  const items = Array.from({ length: 250 }, (_, i) => ({ ...example, id: String(i) }));
  vi.mocked(getClusters)
    .mockResolvedValueOnce({ items, open: 251, total: 251 })
    .mockResolvedValueOnce({
      items: [{ ...example, severity: "high", count: 5, label: "Failed booking" }],
      open: 251, total: 251,
    });
  render(await ClustersPage({ searchParams: Promise.resolve({ sort: "severity", min_size: "3" }) }));
  expect(getClusters).toHaveBeenLastCalledWith(3, 250, 250);
  const list = screen.getAllByRole("listitem");
  expect(list).toHaveLength(25);
  expect(within(list[0]).getByRole("link", { name: "Failed booking" })).toHaveAttribute("href", "/clusters/a");
  expect(within(list[0]).getByTitle("5 of 2,505 occurrences for support")).toHaveTextContent("0.2%");
  expect(within(list[1]).getByText("Unrated")).toBeInTheDocument();
  expect(screen.getByText("251 open")).toBeInTheDocument();
  const current = screen.getByRole("link", { name: /severity, sorted descending. sort ascending/i });
  expect(current).toHaveAttribute("aria-current", "true");
  expect(current).toHaveAttribute("href", "/clusters?sort=severity&dir=asc&min_size=3");
  expect(screen.getByRole("link", { name: /Next/ })).toHaveAttribute("href", "/clusters?sort=severity&dir=desc&min_size=3&page=2");
});

it("keeps keyboard selection and confirmed bulk deletion scoped to visible clusters", async () => {
  const user = userEvent.setup();
  const request = vi.fn().mockResolvedValue({ ok: true });
  vi.stubGlobal("fetch", request);
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(getClusters).mockResolvedValueOnce({
    items: [example, { ...example, id: "b", status: "IGNORED" }], open: 1, total: 2,
  });
  render(await ClustersPage({ searchParams: Promise.resolve({ status: "open" }) }));
  expect(screen.getByRole("button", { name: "Ignore Tool timeout" })).toBeInTheDocument();
  screen.getByRole("checkbox", { name: /Select all clusters/ }).focus();
  await user.keyboard(" ");
  await user.click(screen.getByRole("button", { name: "Delete" }));
  expect(request).toHaveBeenCalledWith("/api/clusters", expect.objectContaining({
    method: "DELETE", body: JSON.stringify({ cluster_ids: ["a"] }),
  }));
});

it("loads just the requested page when the API supplies the impact denominator", async () => {
  vi.mocked(getClusters).mockClear().mockResolvedValueOnce({
    items: [{ ...example, agent_total: 80 }], total: 26, open: 26,
  });
  render(await ClustersPage({ searchParams: Promise.resolve({ page: "2", status: "open", sort: "impact" }) }));
  expect(getClusters).toHaveBeenCalledTimes(1);
  expect(getClusters).toHaveBeenCalledWith(undefined, 25, 25, {
    minSize: undefined, openOnly: true, sort: "impact", direction: "desc",
  });
  expect(screen.getByTitle("10 of 80 occurrences for support")).toHaveTextContent("12.5%");
});
