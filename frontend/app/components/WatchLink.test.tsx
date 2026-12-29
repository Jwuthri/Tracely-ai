import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WatchLink } from "./WatchLink";

let path: string | null = "/audits";
vi.mock("next/navigation", () => ({ usePathname: () => path }));
HTMLDialogElement.prototype.showModal = function () { this.open = true; };
HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event("close")); };
afterEach(() => { path = "/audits"; window.history.replaceState(null, "", "/"); });

const video = () => document.querySelector("video");

it("plays the video for the open tab and stops it on close", () => {
  render(<WatchLink />);
  expect(video()).toBeNull(); // nothing downloads until it is asked for
  window.history.replaceState(null, "", "/audits?tab=rules");
  fireEvent.click(screen.getByRole("button", { name: /Watch me/ }));
  expect(video()).toHaveAttribute("src", "/watch/audits-rules.mp4");
  fireEvent.click(screen.getByText("Close"));
  expect(video()).toBeNull();
});

it("says so when a video fails to load, and is absent on a page without one", () => {
  const { rerender } = render(<WatchLink clip="assistant" />);
  fireEvent.click(screen.getByRole("button", { name: /Watch me/ }));
  fireEvent.error(video()!);
  expect(screen.getByRole("alert")).toHaveTextContent("could not be loaded");
  path = "/settings/account";
  rerender(<WatchLink />);
  expect(screen.queryByRole("button", { name: /Watch me/ })).toBeNull();
});
