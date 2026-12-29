import {fireEvent, render, screen, within} from "@testing-library/react";
import {expect,it} from "vitest";
import {PageHeader} from "./PageHeader";

it("explains the task in place, keeping the documentation available",()=>{
  render(<PageHeader title="Traces" docs="/product/traces" />);
  // jsdom does not implement the browser's modal dialog methods.
  const dialog = document.querySelector("dialog")!;
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  const button = screen.getByRole("button",{name:"Help with Traces and conversations"});
  fireEvent.click(button);
  const panel = within(screen.getByRole("dialog"));
  expect(panel.getByText(/Every conversation/)).toBeVisible();
  expect(panel.getByRole("link",{name:"Docs"})).toHaveAttribute("href",expect.stringContaining("/product/traces"));
  fireEvent.click(panel.getByRole("button",{name:"Close help"}));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("preserves direct documentation for screens without a walkthrough",()=>{
  render(<PageHeader title="Example" docs="/product/example" />);
  expect(screen.getByRole("link",{name:"Docs"})).toHaveAttribute("href",expect.stringContaining("/product/example"));
});
