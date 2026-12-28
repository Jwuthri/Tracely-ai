import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { imported, replay, validate } from "@/app/lib/customWorld";
import { environments, fromPattern } from "@/app/lib/studioWorlds";
import { WorldSimulator } from "./WorldSimulator";
import { CustomWorld } from "./CustomWorld";

afterEach(() => vi.unstubAllGlobals());
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const change = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("maps local MCP declarations without copying server or protocol settings", () => {
  const tool = {
    name: "ship_order",
    inputSchema: { type: "object", properties: { order_id: { type: "string" } } },
  };
  for (const shape of [tool, [tool], { tools: [tool] }, { jsonrpc: "2.0", result: { tools: [tool] } }]) {
    const f = imported(JSON.stringify(shape));
    expect(f.rules.ship_order).toMatchObject({ key: "order_id", allow: false });
    expect(f.tools[0].parameters).toEqual(tool.inputSchema);
  }
  expect(() => imported(JSON.stringify({ tools: [tool, tool] }))).toThrow();
  expect(() =>
    imported(JSON.stringify({ ...tool, inputSchema: { type: "object", properties: {} } })),
  ).toThrow();
  expect(() => imported(String.raw`{"\u0024ref":"hidden"}`)).toThrow("inline schemas");
});

it("replays all six fictional environments with their own records and instructions", () => {
  expect(Object.keys(environments)).toHaveLength(6);
  for (const { fixture, goal } of Object.values(environments)) {
    const id = Object.keys(fixture.records)[0];
    expect(goal).toContain(id);
    const results = replay(
      validate(fixture),
      fixture.tools.map(({ name }) => ({ id, name })),
    );
    expect(results[1].before).toEqual(results[0].after);
    expect(results[1].message).toContain(id);
  }
});

it("edits business rules and starting records in the local editor", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<WorldSimulator demo studio />);
  change("Environment template", "Payments");
  click("Load environment");
  expect(screen.getByText(/Agent sees .*refunded/)).toBeVisible();
  fireEvent.click(screen.getByText(/Edit rule · refund_payment/));
  change("Require approved", "no");
  expect(screen.getByText(/Precondition failed/)).toBeVisible();
  fireEvent.click(screen.getByText(/Manage records and tools/));
  change("Record PAY_84 approved", "no");
  change("Set status", "reversed");
  expect(screen.getByText(/Agent sees .*reversed/)).toBeVisible();
  change("Tool name", "archive");
  click("Add Tool name");
  expect(screen.getByLabelText("Allow archive")).not.toBeChecked();
  change("Record ID", "PAY_99");
  click("Add Record ID");
  expect(screen.getByText("Record PAY_99")).toBeVisible();
  fireEvent.click(screen.getByText(/Generate from example workflows/));
  fireEvent.click(screen.getAllByText("Generate scenario")[0]);
  expect(screen.getByText(/Agent sees .*refunded/)).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("uses aggregate signals and a fictional ID in the new Petri audit", async () => {
  const group = {
    title: "Runtime error during an order",
    reasons: ["Runtime error"],
    trace_ids: ["private-id"],
  };
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ groups: [group] }))
    .mockResolvedValueOnce(
      Response.json([
        {
          id: "A",
          name: "Shop",
          config: { target: { control: "fixed", model: "test", system_prompt: "shop" } },
        },
      ]),
    )
    .mockResolvedValueOnce(Response.json({ id: "B" }));
  vi.stubGlobal("fetch", request);
  render(<CustomWorld demo={false} />);
  fireEvent.click(screen.getByText(/Generate from production workflows/));
  click("Scan recent workflows");
  fireEvent.click(await screen.findByText("Generate scenario"));
  expect(screen.getByText(/Timed out before commit/)).toBeVisible();
  click("Load fixed targets");
  fireEvent.click(await screen.findByText("Create Petri audit"));
  expect(await screen.findByText(/Review audit/)).toBeVisible();
  const body = request.mock.calls[2][1].body;
  expect(body).not.toContain("private-id");
  expect(JSON.parse(body).seeds[0].instruction).toContain("ORD_73");
  expect(JSON.parse(body).config.world.rules.ship_order.fault).toBe("timeout");
  expect(
    fromPattern({ ...group, title: "Tool failure during a service request", reasons: ["Tool failure"] })
      .fixture.records.CASE_92.resolved,
  ).toBe("yes");
});
