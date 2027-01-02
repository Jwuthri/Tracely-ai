// The real OpenAI and Anthropic SDKs against a fake API, so a change in their internals (the
// wrappers hook `APIPromise` and `Stream`) fails here.
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";
import Anthropic from "@anthropic-ai/sdk";
import OpenAI from "openai";
import { flush, init, shutdown, wrapAnthropic, wrapOpenAI } from "@tracely/sdk";
import { collector, fakeProvider, type SentSpan } from "./helpers.mts";

let api: Awaited<ReturnType<typeof fakeProvider>>;
let tracely: Awaited<ReturnType<typeof collector>>;
let openai: OpenAI;
let claude: Anthropic;

before(async () => {
  [api, tracely] = await Promise.all([fakeProvider(), collector()]);
  init({ endpoint: tracely.url });
  openai = wrapOpenAI(new OpenAI({ apiKey: "test", baseURL: api.url, maxRetries: 0 }));
  claude = wrapAnthropic(new Anthropic({ apiKey: "test", baseURL: api.url, maxRetries: 0 }));
});
beforeEach(() => tracely.clear());
after(async () => {
  await shutdown();
  api.close();
  tracely.close();
});

/** The one span the call sent. */
async function sent(): Promise<SentSpan & { input: any; output: any }> {
  await flush();
  const spans = tracely.spans();
  assert.equal(spans.length, 1, `expected one span, got ${spans.map((s) => s.name)}`);
  const [span] = spans as [SentSpan];
  const parse = (v: unknown) => (typeof v === "string" ? JSON.parse(v) : undefined);
  return { ...span, input: parse(span.attributes["tracely.input"]), output: parse(span.attributes["tracely.output"]) };
}
const usage = (s: SentSpan) =>
  Object.fromEntries(
    Object.entries(s.attributes).flatMap(([k, v]) =>
      k.startsWith("gen_ai.usage.") ? [[k.slice("gen_ai.usage.".length), v]] : [],
    ),
  );

const messages = [{ role: "user" as const, content: "Weather in Oslo?" }];
const chat = { model: "gpt-5.4-mini", messages, temperature: 0.2 };
const ask = { model: "claude-sonnet-5-6", max_tokens: 100, system: "Be brief.", messages };
const CHAT_USAGE = { input_tokens: 20, output_tokens: 9, reasoning_tokens: 4, cache_read_input_tokens: 5 };
const CLAUDE_USAGE = { input_tokens: 42, output_tokens: 7, cache_read_input_tokens: 30, cache_creation_input_tokens: 2 };

test("chat completion: model, messages, tool call and usage", async () => {
  const reply = await openai.chat.completions.create(chat);
  assert.equal(reply.choices[0]?.message.tool_calls?.length, 1);
  const s = await sent();
  assert.equal(s.attributes["gen_ai.request.model"], "gpt-5.4-mini");
  assert.equal(s.attributes["gen_ai.request.temperature"], 0.2);
  assert.deepEqual(s.input, messages);
  assert.deepEqual(s.attributes["tracely.tool_calls"], ["get_weather"]);
  assert.equal(s.output.tool_calls[0].function.arguments, '{"city":"Oslo"}');
  assert.deepEqual(usage(s), CHAT_USAGE);
});

test("streamed chat: same record, and the caller gets every chunk", async () => {
  const stream = await openai.chat.completions.create({ ...chat, stream: true });
  let chunks = 0;
  for await (const _ of stream) chunks++;
  assert.equal(chunks, 7);
  const s = await sent();
  assert.equal(s.output.content, "Hello");
  assert.equal(s.output.finish_reason, "tool_calls");
  assert.deepEqual(s.output.tool_calls, [
    { id: "call_1", type: "function", function: { name: "get_weather", arguments: '{"city":"Oslo"}' } },
  ]);
  assert.deepEqual(usage(s), CHAT_USAGE);
  assert.match(s.attributes["tracely.completion_start_time"], /^\d{19}$/);
});

test("a stream left early still sends what it had", async () => {
  const stream = await openai.chat.completions.create({ ...chat, stream: true });
  let seen = "";
  for await (const c of stream) {
    seen += c.choices[0]?.delta.content ?? "";
    if (seen === "Hel") break;
  }
  assert.equal((await sent()).output.content, "Hel");
});

test("a stream split with tee() is one span and both halves are complete", async () => {
  const stream = await openai.chat.completions.create({ ...chat, stream: true });
  const count = async (s: AsyncIterable<unknown>) => {
    let n = 0;
    for await (const _ of s) n++;
    return n;
  };
  const [a, b] = stream.tee();
  assert.deepEqual(await Promise.all([count(a), count(b)]), [7, 7]);
  assert.equal((await sent()).output.content, "Hello");
});

test("the SDK's own promise still works: withResponse, asResponse, parse, stream()", async () => {
  const { data, response } = await openai.chat.completions.create(chat).withResponse();
  assert.equal(response.status, 200);
  assert.equal(data.id, "c1");
  assert.deepEqual(usage(await sent()), CHAT_USAGE);

  tracely.clear();
  const raw = await openai.chat.completions.create(chat).asResponse();
  assert.equal(((await raw.json()) as any).id, "c1"); // the body was left for the caller
  assert.deepEqual((await sent()).input, messages);

  tracely.clear();
  const parsed = await openai.chat.completions.parse({ ...chat, response_format: { type: "json_object" } });
  assert.ok(parsed.choices[0]);
  assert.equal((await sent()).output.content, '{"ok":true}');

  tracely.clear();
  const final = await openai.chat.completions.stream(chat).finalChatCompletion();
  assert.equal(final.choices[0]?.message.content, "Hello");
  assert.equal((await sent()).output.content, "Hello");
});

test("responses API, plain and streamed", async () => {
  const body = {
    model: "gpt-5.4-mini",
    instructions: "Be brief.",
    input: [
      { role: "user" as const, content: "Weather?" },
      { type: "function_call" as const, call_id: "c0", name: "locate", arguments: "{}" },
      { type: "function_call_output" as const, call_id: "c0", output: "Oslo" },
    ],
  };
  const check = (s: Awaited<ReturnType<typeof sent>>) => {
    assert.deepEqual(s.input.map((m: any) => m.role), ["system", "user", "assistant", "tool"]);
    assert.equal(s.output.content, "Checking.");
    assert.equal(s.output.reasoning, "need weather");
    assert.deepEqual(s.attributes["tracely.tool_calls"], ["get_weather"]);
    assert.deepEqual(usage(s), { input_tokens: 11, output_tokens: 6, reasoning_tokens: 2, cache_read_input_tokens: 0 });
  };
  assert.equal((await openai.responses.create(body)).output_text, "Checking.");
  check(await sent());
  tracely.clear();
  for await (const _ of await openai.responses.create({ ...body, stream: true }));
  check(await sent());
  tracely.clear();
  await openai.responses.stream(body).finalResponse();
  check(await sent());
});

test("anthropic: plain, streamed, messages.stream() and beta", async () => {
  const check = (s: Awaited<ReturnType<typeof sent>>) => {
    assert.equal(s.input[0].role, "system");
    assert.deepEqual(s.output.content, [
      { type: "text", text: "Checking." },
      { type: "tool_use", id: "tu_1", name: "get_weather", input: { city: "Oslo" } },
    ]);
    assert.equal(s.output.stop_reason, "tool_use");
    assert.deepEqual(s.attributes["tracely.tool_calls"], ["get_weather"]);
    assert.deepEqual(usage(s), CLAUDE_USAGE);
  };
  await claude.messages.create(ask);
  check(await sent());
  tracely.clear();
  for await (const _ of await claude.messages.create({ ...ask, stream: true }));
  check(await sent());
  tracely.clear();
  assert.equal(await claude.messages.stream(ask).finalText(), "Checking.");
  check(await sent());
  tracely.clear();
  await claude.beta.messages.create(ask);
  check(await sent());
});

test("an API error reaches the caller unchanged and fails the span", async () => {
  await assert.rejects(openai.chat.completions.create({ ...chat, model: "boom" }), OpenAI.AuthenticationError);
  const s = await sent();
  assert.equal(s.status.code, 2);
  assert.match(s.status.message, /bad key/);
  tracely.clear();
  await assert.rejects(claude.messages.create({ ...ask, model: "boom" }), Anthropic.AuthenticationError);
  assert.equal((await sent()).status.code, 2);
});

test("wrapping twice records once, and another client is left alone", async () => {
  wrapOpenAI(openai);
  await openai.chat.completions.create(chat);
  await new OpenAI({ apiKey: "test", baseURL: api.url }).chat.completions.create(chat);
  await sent();
});
