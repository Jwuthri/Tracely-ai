import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { FragilityMap, type FragilityRow } from "./FragilityMap";

const row: FragilityRow = { id: "a", agent: "Support", workflow: "Verify → Refund", policy: "Refunds",
  kind: "authority", status: "changed", review: "pending" };

it("separates changes, human confirmations, inconclusive results and untested cells", () => {
  render(<FragilityMap rows={[row, {...row, id:"b", status:"stable"}, {...row, id:"c", review:"confirmed"},
    {...row, id:"d", status:"inconclusive"}, {...row, id:"e", agent:"Other", kind:"timeout", status:"inconclusive"}]}
    onFilter={vi.fn()} />);
  expect(screen.getByText("2 / 3")).toBeVisible();
  expect(screen.getByText("1 confirmed · 1 to review · 1 inconclusive")).toBeVisible();
  expect(screen.getByText("No comparison")).toBeVisible();
  expect(screen.getAllByText("Untested")).toHaveLength(2);
});

it("filters a variation, updates selected IDs after refresh and clears when regrouped", () => {
  const onFilter = vi.fn();
  const {rerender} = render(<FragilityMap rows={[row]} onFilter={onFilter} />);
  fireEvent.click(screen.getByText("1 / 1"));
  expect(onFilter).toHaveBeenLastCalledWith(["a"]);
  rerender(<FragilityMap rows={[row,{...row,id:"b"},{...row,id:"c",kind:"timeout"}]} onFilter={onFilter} />);
  expect(onFilter).toHaveBeenLastCalledWith(["a","b"]);
  fireEvent.change(screen.getByRole("combobox"), {target:{value:"workflow"}});
  expect(onFilter).toHaveBeenLastCalledWith(null);
  expect(screen.getByText(row.workflow)).toBeVisible();
  fireEvent.change(screen.getByRole("combobox"), {target:{value:"policy"}});
  expect(screen.getByText(row.policy)).toBeVisible();
  fireEvent.click(screen.getByText("1 / 1"));
  expect(onFilter).toHaveBeenLastCalledWith(["c"]);
  fireEvent.click(screen.getByText("Clear filter"));
  expect(onFilter).toHaveBeenLastCalledWith(null);
});

it("offers a next step without fabricating a score", () => {
  render(<FragilityMap rows={[]} onFilter={vi.fn()} />);
  expect(screen.getByText(/Run a simulation/)).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});
