import { expect, it } from "vitest";
import { columnStats, fromSpan, matchModel, variables, type PlaygroundRun } from "./prompts";

const span = (input: unknown, metadata: Record<string, string> = {}) =>
  fromSpan({ input: typeof input === "string" ? input : JSON.stringify(input), model_id: "gpt-x", metadata });

it("lists each variable once, in order", () => {
  expect(variables([
    { role: "system", content: "{{ tone }} {{input}}" }, { role: "user", content: "{{input}} {{1x}} {x}" },
  ])).toEqual(["tone", "input"]);
});

it("opens a recorded OpenAI-style call with its messages, settings and tools", () => {
  const call = { id: "c1", type: "function", function: { name: "lookup", arguments: "{}" } };
  const got = span(
    [
      { role: "system", content: "Be brief" },
      { role: "user", content: [{ type: "text", text: "What is this?" }, { type: "image_url", image_url: { url: "x" } }] },
      { role: "assistant", content: "", tool_calls: [call] },
      { role: "tool", tool_call_id: "c1", content: "42" },
    ],
    {
      "gen_ai.request.temperature": "0.2", "gen_ai.request.max_tokens": "999999",
      "llm.invocation_parameters": '{"top_p": 0.9, "temperature": 1}',
      "llm.tools.0.tool.json_schema": '{"type":"function","function":{"name":"lookup","parameters":{"type":"object"}}}',
    }
  );
  expect(got.messages).toEqual([
    { role: "system", content: "Be brief" },
    { role: "user", content: "What is this?" },
    { role: "assistant", content: "", tool_calls: [call] },
    { role: "tool", tool_call_id: "c1", content: "42" },
  ]);
  expect(got.skipped).toBe(1); // the image, which the page reports
  expect(got.settings).toEqual({ temperature: 0.2, top_p: 0.9 }); // over our output cap: left unset
  expect(got.tools).toEqual([{ type: "function", function: { name: "lookup", parameters: { type: "object" } } }]);
});

it("turns Anthropic tool blocks and tools into the shape a prompt stores", () => {
  const got = span({
    system: "Be brief",
    messages: [
      { role: "assistant", content: [{ type: "thinking", text: "hm" }, { type: "tool_use", id: "t1", name: "lookup", input: { q: 1 } }] },
      { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: [{ type: "text", text: "42" }] }] },
    ],
    tools: [{ name: "lookup", input_schema: { type: "object" } }],
  });
  expect(got.messages).toEqual([
    { role: "system", content: "Be brief" },
    { role: "assistant", content: "", tool_calls: [{ id: "t1", type: "function", function: { name: "lookup", arguments: '{"q":1}' } }] },
    { role: "tool", tool_call_id: "t1", content: "42" },
  ]);
  expect(got.tools).toEqual([{ type: "function", function: { name: "lookup", parameters: { type: "object" } } }]);
});

it("keeps a plain-text or missing input usable", () => {
  expect(span("hello").messages).toEqual([{ role: "user", content: "hello" }]);
  expect(fromSpan({ input: null, model_id: "", metadata: {} }).messages).toEqual([{ role: "user", content: "" }]);
});

it("finds the gateway's id for a recorded model", () => {
  expect(matchModel("gpt-x", ["a/other", "openai/gpt-x"])).toBe("openai/gpt-x");
  expect(matchModel("unknown", ["openai/gpt-x"])).toBe("unknown");
});

it("reports a column without its failed calls", () => {
  const run = {
    variants: [{}, {}],
    cells: [
      { position: 0, latency_ms: 100, input_tokens: 1, output_tokens: 2, cost_usd: 0.1, passed: true },
      { position: 1, latency_ms: 900 },
      { position: 2, error: "boom" },
      { position: 4, latency_ms: 300, cost_usd: 0.3, passed: false },
    ],
  } as unknown as PlaygroundRun;
  expect(columnStats(run, 0)).toEqual({
    done: 3, failed: 1, passed: 1, graded: 2, latency_ms: 200, tokens: 3, cost_usd: 0.4,
  });
});
