import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LlmKeyPanel } from "./LlmKeyPanel";

afterEach(() => vi.unstubAllGlobals());

it("checks the saved key without sending credentials and clears stale results on retry", async () => {
  const response = (data: object) => ({ ok: true, json: async () => data });
  const fetcher = vi.fn()
    .mockResolvedValueOnce(response({ configured: true }))
    .mockResolvedValueOnce(response({ status: "valid" }))
    .mockResolvedValueOnce(response({ status: "unavailable" }));
  vi.stubGlobal("fetch", fetcher);
  render(<LlmKeyPanel />);
  fireEvent.click(await screen.findByText("Test API key"));
  expect(screen.getByText("Testing…")).toBeDisabled();
  expect(screen.getByText("Remove")).toBeDisabled();
  expect(await screen.findByRole("status")).toHaveTextContent("OpenRouter accepted");
  expect(fetcher).toHaveBeenLastCalledWith("/api/project/llm-key/test", { method: "POST" });
  fireEvent.click(screen.getByText("Test API key"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Try again later");
  expect(screen.queryByRole("status")).toBeNull();
});
