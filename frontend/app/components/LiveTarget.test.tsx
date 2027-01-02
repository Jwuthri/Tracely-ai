import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LiveTarget } from "./LiveTarget";

afterEach(() => vi.unstubAllGlobals());

const answer = (body: object, ok = true) =>
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok, json: async () => body }));
const target = { agent: "support", configured: true, host: "staging.example.com", max_requests: 20, max_turns: 30, min_turns: 5 };

it("names the host, the real actions and the most requests before anyone can confirm", async () => {
  answer(target);
  const confirm = vi.fn();
  render(<LiveTarget auditId="a1" conversations={4} confirmed={false} onConfirm={confirm} />);
  expect(await screen.findByText("staging.example.com")).toBeVisible();
  expect(screen.getByText(/may take real actions/)).toBeVisible();
  expect(screen.getByText(/staging copy/)).toBeVisible();
  expect(screen.getByText(/At most 20 requests: 4 conversations × 5 messages/)).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(confirm).toHaveBeenCalledWith(true);
});

it("does not let a run over the cap be confirmed", async () => {
  answer(target);
  render(<LiveTarget auditId="a1" conversations={5} confirmed={false} onConfirm={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("5 conversations of at least 5 messages do not fit the cap of 20");
  expect(screen.getByRole("checkbox")).toBeDisabled();
});

it("asks for an endpoint when the agent has none, and offers no confirmation", async () => {
  answer({ ...target, configured: false, host: "" });
  render(<LiveTarget auditId="a1" conversations={4} confirmed={false} onConfirm={vi.fn()} />);
  expect(await screen.findByRole("link", { name: /Scenarios/ })).toHaveAttribute("href", "/scenarios");
  expect(screen.queryByRole("checkbox")).toBeNull();
});
