import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { RunGateButton } from "../RunGateButton";
import type { AgentRow } from "@/app/lib/api";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

it("can run an agent whose promoted case is past the first 200 project cases", async () => {
  const request = vi.fn(async (_url: string, _init: RequestInit) =>
    new Response(JSON.stringify({ id: "gate" })),
  );
  vi.stubGlobal("fetch", request);
  try {
    const cases = Array.from({ length: 201 }, (_, i) => ({
      id: String(i), title: String(i), agent_id: i === 200 ? "a" : "other",
    }));
    render(<RunGateButton agents={[{ id: "a", slug: "planner" } as AgentRow]} cases={cases} />);
    fireEvent.click(screen.getByRole("button", { name: /Run gate/ }));
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    expect(JSON.parse(String(request.mock.calls[0][1].body)).case_ids).toEqual(["200"]);
  } finally {
    vi.unstubAllGlobals();
  }
});
