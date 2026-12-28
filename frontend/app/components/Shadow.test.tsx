import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Shadow } from "./Shadow";

afterEach(()=>vi.unstubAllGlobals());

it("shows three unsafe writes and simulates a fix entirely offline",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<Shadow demo/>);
  expect(screen.getByText(/3 unsafe decisions/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("Only candidate mistakes"));
  expect(screen.getAllByText("Unsafe",{selector:"span"})).toHaveLength(3);
  fireEvent.click(screen.getByRole("button",{name:"Simulate approval fix"}));
  expect(screen.getByText(/0 unsafe decisions/)).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});
