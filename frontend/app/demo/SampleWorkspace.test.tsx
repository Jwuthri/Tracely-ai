import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import DemoPage from "./page";

vi.mock("@/app/lib/auth", () => ({ requireSession: vi.fn() }));

afterEach(() => vi.unstubAllGlobals());

it("lets people inspect a failed call and compare real-looking sample runs without accessing a project", async () => {
  vi.stubGlobal("fetch", vi.fn());
  const user = userEvent.setup();
  localStorage.clear();
  render(await DemoPage());
  expect(screen.getByRole("heading", { name: "Sample workspace" })).toBeVisible();
  expect(screen.getByText("Read only")).toBeVisible();
  expect(screen.getAllByRole("link")).toHaveLength(1);
  expect(screen.getByRole("link", { name: /Exit demo/ })).toHaveAttribute("href", "/setup");
  expect(screen.getByText(/I’ve issued your/)).toBeVisible();
  expect(screen.getAllByText(/Gateway Timeout/).length).toBeGreaterThan(0);
  await user.click(screen.getByText("How to fix it"));
  expect(screen.getByText(/Check the payment status/)).toBeVisible();

  await user.click(screen.getByRole("button", { name: /lookup_return/ }));
  expect(screen.queryByText(/Gateway Timeout/)).toBeNull();
  expect(screen.getAllByText(/refundable_usd/).length).toBeGreaterThan(0);

  await user.click(screen.getByRole("button", { name: /Refund with a receipt/ }));
  expect(screen.getByText(/The payment succeeded/)).toBeVisible();
  expect(screen.queryByText("How to fix it")).toBeNull();
  expect(screen.getAllByText(/"succeeded"/).length).toBeGreaterThan(0);
  await user.click(screen.getByRole("button", { name: /Split delivery/ }));
  await user.click(screen.getByRole("button", { name: /track_parcel/ }));
  expect(screen.getAllByText(/in_transit/).length).toBeGreaterThan(0);
  await user.click(screen.getByRole("button", { name: /Refund promised/ }));
  expect(screen.getByRole("button", { name: /issue_refund/ })).toHaveAttribute("aria-pressed", "true");
  expect(fetch).not.toHaveBeenCalled();
  expect(localStorage.length).toBe(0);
});
