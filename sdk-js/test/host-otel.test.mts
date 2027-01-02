// An application with OpenTelemetry of its own, pointed at another vendor.
import assert from "node:assert/strict";
import { test } from "node:test";
import { context, trace as otel } from "@opentelemetry/api";
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks";
import { AlwaysOffSampler, InMemorySpanExporter, SimpleSpanProcessor, TracerProvider } from "@opentelemetry/sdk-trace";
import { flush, init, observe, setIO, shutdown } from "@tracely/sdk";
import { collector } from "./helpers.mts";

test("the host's tracing and ours stay apart", async () => {
  process.env.OTEL_EXPORTER_OTLP_HEADERS = "x-vendor-key=host-secret";
  process.env.OTEL_TRACES_SAMPLER = "always_off";
  const theirs = new InMemorySpanExporter();
  const host = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter: theirs })] });
  context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable());
  otel.setGlobalTracerProvider(host);
  const backend = await collector();
  init({ endpoint: backend.url });
  assert.equal(otel.getTracerProvider().constructor.name, "ProxyTracerProvider");

  const tool = observe(() => 1, { name: "tool" });
  const agent = observe(() => tool(), { name: "agent" });
  await host.getTracer("http").startActiveSpan("GET /chat", async (span) => {
    setIO({ input: "a private prompt" }); // no span of ours is active
    agent();
    span.end();
  });
  await flush();

  assert.deepEqual(theirs.getFinishedSpans().map((s) => s.name), ["GET /chat"]);
  assert.deepEqual(theirs.getFinishedSpans()[0]?.attributes, {});
  const [inner, root] = backend.spans();
  assert.equal(root?.name, "agent");
  // Its parent never reaches Tracely, so it must say it is the root itself.
  assert.equal(root?.attributes["tracely.is_app_root"], true);
  assert.equal(inner?.attributes["tracely.is_app_root"], undefined);
  assert.equal(backend.headers[0]?.["x-vendor-key"], undefined);

  backend.clear();
  const unsampled = new TracerProvider({ sampler: new AlwaysOffSampler() });
  unsampled.getTracer("http").startActiveSpan("GET /", () => agent());
  await flush();
  assert.equal(backend.spans().length, 2, "the host's sampling must not drop our traces");
  await shutdown();
  backend.close();
});
