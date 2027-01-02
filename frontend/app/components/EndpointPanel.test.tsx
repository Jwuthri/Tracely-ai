import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EndpointPanel } from "./EndpointPanel";

afterEach(() => vi.unstubAllGlobals());

it("saves the approved preview hosts, and sends the token only where it was ticked", async () => {
  const fetch = vi.fn().mockImplementation((_url, init) =>
    Promise.resolve(Response.json(init ? { has_token: true } : {
      agent_id: "a", configured: true, url: "https://staging.test/chat",
      approved_hosts: [{ host: "old.test", credentials: true }],
    })));
  vi.stubGlobal("fetch", fetch);
  const ready = vi.fn();
  render(<EndpointPanel agentSlug="bot" onConfigured={ready} />);
  fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
  fireEvent.click(screen.getByRole("button", { name: "Add host" }));
  fireEvent.change(screen.getByLabelText("Preview host 2"), { target: { value: "pr-*.acme.dev" } });
  fireEvent.click(screen.getByRole("button", { name: "Add host" })); // left blank, not sent
  fireEvent.click(screen.getByRole("button", { name: "Save endpoint" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(JSON.parse(fetch.mock.calls[1][1].body).approved_hosts).toEqual([
    { host: "old.test", credentials: true }, { host: "pr-*.acme.dev", credentials: false },
  ]);
});
