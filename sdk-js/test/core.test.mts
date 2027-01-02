import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { after, before, beforeEach, test } from "node:test";
import { promisify } from "node:util";
import * as tracely from "@tracely/sdk";
import { collector, serve, type SentSpan } from "./helpers.mts";

const { observe, trace, flush } = tracely;
let backend: Awaited<ReturnType<typeof collector>>;

test("before init, wrapped functions just run", async () => {
  const add = observe((a: number, b: number) => a + b);
  assert.equal(trace({ agent: "x" }, () => add(1, 2)), 3);
  tracely.setUsage({ inputTokens: 1 });
  await flush();
});

before(async () => {
  backend = await collector();
});
beforeEach(() => {
  backend.clear();
  tracely.init({ endpoint: backend.url, apiKey: "k_test", agent: "support", env: "staging" });
});
after(async () => {
  await tracely.shutdown();
  backend.close();
});

const sent = async () => {
  await flush();
  return backend.spans();
};
const named = (spans: SentSpan[], name: string): SentSpan => {
  const found = spans.filter((s) => s.name === name);
  assert.equal(found.length, 1, `${name} in ${spans.map((s) => s.name)}`);
  return found[0] as SentSpan;
};

test("observed calls nest, and carry the run context", async () => {
  const search = observe(async (q: { city: string }) => ({ temp: q.city.length }), { name: "search", asType: "tool" });
  const agent = observe(async function planner(goal: string) {
    await new Promise((r) => setTimeout(r, 2));
    await search({ city: "Oslo" });
    return `done: ${goal}`;
  }, { asType: "agent" });
  const out = await trace(
    { conversation: "c1", turn: 0, user: "u1", metadata: { plan: "pro", seats: 3 } },
    () => trace({ agent: "billing", metadata: { region: "eu" } }, () => agent("refund")),
  );
  assert.equal(out, "done: refund");
  const spans = await sent();
  const root = named(spans, "planner");
  const tool = named(spans, "search");
  assert.equal(root.parentSpanId, undefined);
  assert.equal(tool.parentSpanId, root.spanId);
  assert.equal(tool.traceId, root.traceId);
  for (const s of [root, tool]) {
    const a = s.attributes;
    assert.equal(a["tracely.env"], "staging");
    assert.equal(a["tracely.agent.id"], "billing");
    assert.equal(a["tracely.conversation.id"], "c1");
    assert.equal(a["tracely.turn.index"], 0);
    assert.equal(a["tracely.user.id"], "u1");
    assert.equal(a["tracely.metadata.plan"], "pro");
    assert.equal(a["tracely.metadata.seats"], 3);
    assert.equal(a["tracely.metadata.region"], "eu");
  }
  assert.equal(tool.attributes["tracely.input"], '{"city":"Oslo"}');
  assert.equal(root.attributes["tracely.output"], "done: refund");
  assert.equal(backend.headers.at(-1)?.authorization, "Bearer k_test");
});

test("concurrent runs never mix", async () => {
  const work = observe(async (id: string) => {
    await new Promise((r) => setTimeout(r, Math.random() * 10));
    return inner(id);
  }, { name: "work" });
  const inner = observe(async (id: string) => id, { name: "inner" });
  const ids = Array.from({ length: 20 }, (_, i) => `c${i}`);
  await Promise.all(ids.map((id) => trace({ conversation: id }, () => work(id))));
  const spans = await sent();
  assert.equal(spans.length, 40);
  for (const s of spans) assert.equal(s.attributes["tracely.conversation.id"], s.attributes["tracely.input"]);
  assert.equal(new Set(spans.map((s) => s.traceId)).size, 20);
});

test("an error is rethrown as it was and fails the span", async () => {
  const boom = new TypeError("no such user");
  const sync = observe(() => { throw boom; }, { name: "sync" });
  const later = observe(async () => { throw boom; }, { name: "later" });
  assert.throws(sync, (e) => e === boom);
  await assert.rejects(later, (e) => e === boom);
  const spans = await sent();
  for (const s of spans) assert.deepEqual(s.status, { code: 2, message: "no such user" });
  assert.equal(spans.length, 2);
});

test("an async generator is one span, open until it is consumed", async () => {
  const inner = observe(() => 1, { name: "inner" });
  const tokens = observe(async function* answer(q: string) {
    yield "Hel";
    inner();
    yield "lo";
  });
  let text = "";
  for await (const t of tokens("hi")) text += t;
  assert.equal(text, "Hello");
  for await (const _ of tokens("left early")) break;
  const spans = await sent();
  const [full, early] = spans.filter((s) => s.name === "answer") as [SentSpan, SentSpan];
  assert.equal(full.attributes["tracely.output"], "Hello");
  assert.equal(named(spans, "inner").parentSpanId, full.spanId);
  assert.equal(early.attributes["tracely.output"], "Hel");
});

test("values JSON cannot hold never break the call", async () => {
  const circular: Record<string, unknown> = { n: 10n, file: Buffer.alloc(5_000_000), when: new Map([["a", 1]]) };
  circular.self = circular;
  const hostile = { get x(): string { throw new Error("no"); } };
  const wide: unknown[] = [];
  let layer: object = {};
  for (let i = 0; i < 40; i++) layer = { a: layer, b: layer }; // 2^40 paths through 40 objects
  wide.push(layer);
  const id = observe((v: unknown) => v, { name: "id", captureOutput: false });
  const started = performance.now();
  for (const v of [circular, hostile, wide, "cut \ud83d", Symbol("s"), () => 1]) assert.equal(id(v), v);
  assert.ok(performance.now() - started < 1000, "serializing took too long");
  const inputs = (await sent()).map((s) => s.attributes["tracely.input"]);
  assert.equal(inputs.length, 6);
  assert.equal(inputs[0], '{"n":"10","file":"<5000000 bytes>","when":{"a":1},"self":"[circular]"}');
  assert.equal(inputs[3], "cut \ufffd"); // half an emoji would make the backend refuse the batch
});

test("setUsage, setMetadata and error apply to the current span", async () => {
  const call = observe(async () => {
    tracely.setUsage({ inputTokens: 12, outputTokens: 3, thinkingTokens: 1, cachedTokens: 4 });
    tracely.setMetadata({ prompt: "v2" });
    tracely.error("empty answer");
  }, { name: "call", asType: "generation", model: "my-model" });
  await call();
  const s = named(await sent(), "call");
  assert.equal(s.attributes["gen_ai.usage.input_tokens"], 12);
  assert.equal(s.attributes["gen_ai.usage.cache_read_input_tokens"], 4);
  assert.equal(s.attributes["gen_ai.request.model"], "my-model");
  assert.equal(s.attributes["tracely.metadata.prompt"], "v2");
  assert.deepEqual(s.status, { code: 2, message: "empty answer" });
});

test("traceparent joins the caller's trace, and a bad one is ignored", async (t) => {
  const warn = t.mock.method(console, "warn", () => {});
  const run = observe(() => 1, { name: "run" });
  const traceId = "5b8efff798038103d269b633813fc60c";
  trace({ traceparent: `00-${traceId}-eee19b7ec3c1b174-00` }, run);
  trace({ traceparent: "garbage" }, run);
  trace({ traceparent: null }, run);
  const [joined, own] = (await sent()) as [SentSpan, SentSpan];
  assert.equal(joined.traceId, traceId);
  assert.equal(joined.parentSpanId, "eee19b7ec3c1b174");
  assert.notEqual(own.traceId, traceId);
  assert.equal(own.parentSpanId, undefined);
  assert.equal(warn.mock.callCount(), 1);
});

test("flush waits for a batch that is already on its way", async () => {
  await tracely.shutdown();
  let arrived = 0;
  const slow = await serve((body, res) => {
    setTimeout(() => {
      arrived += body.resourceSpans[0].scopeSpans[0].spans.length;
      res.end("{}");
    }, 100);
  });
  tracely.init({ endpoint: slow.url });
  const tick = observe(() => 1);
  for (let i = 0; i < 64; i++) tick(); // a full batch leaves on its own
  tick();
  await flush();
  assert.equal(arrived, 65);
  await tracely.shutdown();
  slow.close();
});

test("a busy backend is retried, a refusal is not", async (t) => {
  await tracely.shutdown();
  const warn = t.mock.method(console, "warn", () => {});
  const answers = [503, 200, 401];
  let calls = 0;
  const flaky = await serve((_, res) => {
    res.writeHead(answers[calls++] ?? 500).end();
  });
  tracely.init({ endpoint: flaky.url, apiKey: "secret-key" });
  const tick = observe(() => 1);
  tick();
  await flush();
  assert.equal(calls, 2);
  assert.equal(warn.mock.callCount(), 0);
  for (let i = 0; i < 2; i++) {
    tick();
    await flush();
  }
  assert.equal(warn.mock.callCount(), 1, "one warning, not one per batch");
  assert.match(String(warn.mock.calls[0]?.arguments[0]), /HTTP 401/);
  assert.doesNotMatch(String(warn.mock.calls[0]?.arguments[0]), /secret-key/);
  await tracely.shutdown();
  flaky.close();
});

test("a backend that hangs or is down never holds the host up", async (t) => {
  await tracely.shutdown();
  t.mock.method(console, "warn", () => {});
  const hung = await serve(() => {});
  for (const endpoint of [hung.url, "http://127.0.0.1:1", "not a url"]) {
    tracely.init({ endpoint });
    const tick = observe((n: number) => n);
    const started = performance.now();
    for (let i = 0; i < 5000; i++) tick(i); // more than the queue holds: extra spans are dropped
    assert.ok(performance.now() - started < 1500, `${endpoint} slowed the host down`);
    await tracely.shutdown(200);
    assert.ok(performance.now() - started < 2500, `${endpoint} held up shutdown`);
  }
  hung.close();
});

test("a script that just ends still sends its spans", async () => {
  const code = `
    import { init, observe } from "@tracely/sdk";
    init({ endpoint: process.env.URL });
    observe(() => 1, { name: "last" })();
  `;
  const cwd = new URL("..", import.meta.url);
  const args = ["--input-type=module", "-e", code];
  await promisify(execFile)(process.execPath, args, { cwd, env: { ...process.env, URL: backend.url } });
  assert.deepEqual(backend.spans().map((s) => s.name), ["last"]);
});

test("without `env`, the environment is the one the host's OpenTelemetry resource names", async () => {
  const code = `
    import { init, observe } from "@tracely/sdk";
    init({ endpoint: process.env.URL });
    observe(() => 1, { name: "host env" })();
  `;
  const env = {
    ...process.env, URL: backend.url, OTEL_RESOURCE_ATTRIBUTES: "team=a,deployment.environment.name=staging",
  };
  await promisify(execFile)(process.execPath, ["--input-type=module", "-e", code], { cwd: new URL("..", import.meta.url), env });
  const sent = JSON.stringify(backend.bodies.at(-1));
  assert.ok(sent.includes('"deployment.environment.name"') && sent.includes('"staging"'));
  assert.ok(!sent.includes('"tracely.env"'));
});
