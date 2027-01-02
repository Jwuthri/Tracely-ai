// Runs a whole agent and keeps what the SDK put on the wire in `capture.json`. The backend test
// `backend/tests/test_ts_sdk_capture.py` feeds that file to the real OTLP parser and span mapper.
// Here it is checked against what the SDK sends today, so the two can never drift apart.
// After a deliberate change: `UPDATE_CAPTURE=1 pnpm test`, then run the backend test.
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { test } from "node:test";
import { OpenTelemetry } from "@ai-sdk/otel";
import Anthropic from "@anthropic-ai/sdk";
import { generateText, registerTelemetry, stepCountIs, streamText, tool } from "ai";
import { MockLanguageModelV4, simulateReadableStream } from "ai/test";
import OpenAI from "openai";
import { z } from "zod";
import { flush, init, observe, shutdown, trace, wrapAnthropic, wrapOpenAI } from "@tracely/sdk";
import { collector, fakeProvider } from "./helpers.mts";

const FILE = new URL("capture.json", import.meta.url);

/** Replaces what differs on every run. `ids` also numbers the ids, which the file keeps real. */
function scrub(body: unknown, { ids }: { ids: boolean }): any {
  const seen = new Map<string, string>();
  return JSON.parse(JSON.stringify(body), (key, value) => {
    if (ids && /^(trace|span|parentSpan)Id$/.test(key)) {
      if (!seen.has(value)) seen.set(value, `id-${seen.size}`);
      return seen.get(value);
    }
    if (ids && key.endsWith("UnixNano")) return "0";
    if (/stacktrace|duration|time_(to|per)_|response\.id$/.test(value?.key ?? "")) return undefined;
    if (ids && value?.key === "tracely.completion_start_time") return { key: value.key };
    return value;
  });
}
const dropHoles = (v: any): any =>
  Array.isArray(v) ? v.filter((x) => x != null).map(dropHoles)
  : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, dropHoles(x)]))
  : v;

function mockModel() {
  const usage = {
    inputTokens: { total: 10, noCache: 7, cacheRead: 3, cacheWrite: 0 },
    outputTokens: { total: 5, text: 4, reasoning: 1 },
  };
  const finish = (unified: string) => ({ unified, raw: unified });
  let step = 0;
  return new MockLanguageModelV4({
    provider: "openai.responses",
    modelId: "gpt-5.4-mini",
    doGenerate: async () =>
      (step++ === 0
        ? { content: [{ type: "tool-call", toolCallId: "t1", toolName: "get_forecast", input: '{"city":"Oslo"}' }], finishReason: finish("tool-calls"), usage, warnings: [] }
        : { content: [{ type: "text", text: "Sunny" }], finishReason: finish("stop"), usage, warnings: [] }) as never,
    doStream: async () => ({
      stream: simulateReadableStream({
        chunks: [
          { type: "stream-start", warnings: [] },
          { type: "text-start", id: "1" },
          { type: "text-delta", id: "1", delta: "Take " },
          { type: "text-delta", id: "1", delta: "a coat" },
          { type: "text-end", id: "1" },
          { type: "finish", finishReason: finish("stop"), usage },
        ] as never[],
      }),
    }),
  });
}

test("the committed capture is what the SDK sends", async () => {
  const [api, tracely] = await Promise.all([fakeProvider(), collector()]);
  const tracer = init({ endpoint: tracely.url, serviceName: "travel", env: "staging" });
  const openai = wrapOpenAI(new OpenAI({ apiKey: "test", baseURL: api.url }));
  const claude = wrapAnthropic(new Anthropic({ apiKey: "test", baseURL: api.url }));
  const messages = [{ role: "user" as const, content: "Weather in Oslo?" }];

  const getWeather = observe(async (q: { city: string }) => ({ city: q.city, temp_c: 3 }), {
    name: "get_weather", asType: "tool",
  });
  const book = observe(async (_: { city: string }): Promise<string> => {
    throw new Error("no rooms left");
  }, { name: "book_hotel", asType: "tool" });

  const planner = observe(async function planner(_goal: string) {
    const stream = await openai.chat.completions.create({ model: "gpt-5.4-mini", messages, stream: true });
    for await (const _ of stream);
    await getWeather({ city: "Oslo" });
    await claude.messages.create({ model: "claude-sonnet-5-6", max_tokens: 50, system: "Be brief.", messages });
    await book({ city: "Oslo" }).catch(() => {});
    return "Pack a coat 🧥";
  }, { asType: "agent" });
  const context = { agent: "trip-planner", conversation: "conv-1", user: "u_7", metadata: { plan: "pro" } };
  await trace({ ...context, turn: 0 }, () => planner("Plan a trip to Oslo"));

  // Version 7 of the AI SDK sends nothing until an integration is registered.
  const tools = {
    get_forecast: tool({
      description: "Forecast for a city",
      inputSchema: z.object({ city: z.string() }),
      execute: async ({ city }) => ({ city, temp_c: 3 }),
    }),
  };
  const ask = () => generateText({ model: mockModel(), tools, prompt: "Forecast?", instructions: "Be brief.", stopWhen: stepCountIs(3) });
  await flush();
  const before = tracely.spans().length;
  await ask();
  await flush();
  assert.equal(tracely.spans().length, before);

  registerTelemetry(new OpenTelemetry({ tracer }));
  await trace({ ...context, turn: 1 }, ask);
  // Created inside the run, read outside of it, as a web framework does with a streamed reply.
  const reply = trace({ ...context, turn: 2 }, () => streamText({ model: mockModel(), prompt: "Coat?" }));
  let text = "";
  for await (const part of reply.textStream) text += part;
  assert.equal(text, "Take a coat");
  await shutdown();
  api.close();
  tracely.close();

  const bodies = dropHoles(scrub(tracely.bodies, { ids: false }));
  if (process.env.UPDATE_CAPTURE) writeFileSync(FILE, `${JSON.stringify(bodies, null, 1)}\n`);
  const committed = JSON.parse(readFileSync(FILE, "utf8"));
  assert.deepEqual(scrub(bodies, { ids: true }), scrub(committed, { ids: true }));
});
