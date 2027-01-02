import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ModelProviders } from "./ModelProviders";

it("explains plan usage the first time only, then just confirms a reconnect", async () => {
  localStorage.clear();
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  vi.stubGlobal("fetch", vi.fn(async () =>
    Response.json({ chatgpt: { enabled: true, connected: true, email: "me@example.org" }, local: false })));
  window.history.replaceState(null, "", "/settings/api-keys?plan=connected#model-providers");
  const first = render(<ModelProviders />);
  expect(await screen.findByRole("dialog")).toHaveTextContent("You’re using your ChatGPT plan");
  expect(window.location.search).toBe("");
  first.unmount();

  window.history.replaceState(null, "", "/settings/api-keys?plan=connected#model-providers");
  render(<ModelProviders />);
  expect(await screen.findByText("ChatGPT connected.")).toBeVisible();
  expect(screen.queryByRole("dialog")).toBeNull();
});
