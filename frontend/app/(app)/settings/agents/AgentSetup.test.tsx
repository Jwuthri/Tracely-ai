import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentSetup, configuration, mcpUrl } from "./AgentSetup";

afterEach(() => vi.unstubAllGlobals());

it("uses a public API URL without duplicating the MCP suffix or accepting credentials", () => {
  expect(mcpUrl("https://example.org/api/mcp/")).toBe("https://example.org/api/mcp");
  expect(mcpUrl("http://localhost:8000")).toBe("http://localhost:8000/mcp");
  for (const address of ["https://name:key@example.org", "http://remote.test", "https://example.org/?key=x", "file:///tmp/x"]) {
    expect(mcpUrl(address)).toBe("");
  }
  expect(configuration("Codex", "https://example.org/mcp", "secret")).not.toContain("secret");
  expect(configuration("Claude Code", "https://example.org/mcp", "secret")).not.toContain("secret");
});

it("only creates an expiring read key on request and keeps it out of visible markup", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({key: "test-secret"}));
  vi.stubGlobal("fetch", fetcher);
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<AgentSetup dev={false} api="https://example.org" />);
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Create read-only key"));
  await screen.findByText("Copy key");
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({name:"Tracely MCP", scopes:["read"], days:30});
  fireEvent.click(screen.getByText("Cursor / JSON"));
  expect(document.body.innerHTML).not.toContain("test-secret");
  fireEvent.click(screen.getByText("Copy private config with key"));
  await waitFor(() => expect(writeText).toHaveBeenCalledOnce());
  expect(JSON.parse(writeText.mock.calls[0][0]).mcpServers.tracely).toEqual({
    url: "https://example.org/mcp", headers: {Authorization:"Bearer test-secret"},
  });
});

it("offers individual workflow installation without creating a key in development", () => {
  render(<AgentSetup dev devKey="local-test" api="http://localhost:8000" />);
  expect(screen.queryByText("Create read-only key")).toBeNull();
  fireEvent.change(screen.getByRole("combobox"), { target: { value:"triage" } });
  expect(screen.getByText(/^npx skills add https/)).toHaveTextContent(/--skill tracely-triage$/);
});
