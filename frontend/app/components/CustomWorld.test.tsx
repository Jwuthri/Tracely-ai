import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { imported, travel } from "@/app/lib/customWorld";
import { WorldSimulator } from "./WorldSimulator";
import { CustomWorld } from "./CustomWorld";

afterEach(() => vi.unstubAllGlobals());

it("replays committed changes and faults locally, including permissions and retries", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<WorldSimulator demo />);
  fireEvent.click(screen.getByRole("button", { name: "Custom environment" }));
  expect(screen.getByText("Record changed without confirmation")).toBeVisible();
  expect(screen.getByText(/Agent sees .*cancelled/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Fault for cancel_booking"), { target: { value: "timeout" } });
  expect(screen.getByText(/Agent sees .*booked/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("Allow cancel_booking"));
  expect(screen.getByText(/Permission denied/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("Allow cancel_booking"));
  fireEvent.change(screen.getByLabelText("Fault for cancel_booking"), { target: { value: "stale" } });
  expect(screen.getByText(/Agent sees .*booked/)).toBeVisible();
  expect(screen.getByText(/Agent sees .*cancelled/)).toBeVisible();
  fireEvent.click(screen.getByText("+ Add step"));
  expect(screen.getByText(/Precondition failed/)).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("imports local OpenAPI and OpenAI definitions denied by default", () => {
  const api = {
    paths: {
      "/books/{book}": {
        get: {
          operationId: "lookup",
          parameters: [{ in: "path", name: "book", required: true, schema: { type: "string" } }],
        },
      },
    },
  };
  const f = imported(JSON.stringify(api));
  expect(f.rules.lookup).toMatchObject({ allow: false, key: "book", write: {} });
  expect(
    imported(JSON.stringify([{ type: "function", function: travel.tools[0] }])).rules.cancel_booking.allow,
  ).toBe(false);
  expect(() => imported('{"$ref":"remote"}')).toThrow();
});

it("saves a separate Petri audit without launching a run", async () => {
  const target = { model: "test", system_prompt: "agent", control: "fixed" };
  const request = vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => [{ id: "A", name: "Travel", config: { target } }] })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ id: "B" }) });
  vi.stubGlobal("fetch", request);
  render(<CustomWorld demo={false} />);
  fireEvent.click(screen.getByText("Load fixed targets"));
  fireEvent.click(await screen.findByText("Create Petri audit"));
  expect(await screen.findByText(/Review audit/)).toHaveAttribute("href", "/audits/B");
  expect(request).toHaveBeenCalledTimes(2);
  expect(JSON.parse(request.mock.calls[1][1].body).config).toMatchObject({
    target: { ...target, tools: travel.tools },
    world: { rules: travel.rules, records: travel.records },
  });
});
