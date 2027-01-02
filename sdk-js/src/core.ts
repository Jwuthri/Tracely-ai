import { AsyncLocalStorage } from "node:async_hooks";
import {
  context,
  createContextKey,
  isSpanContextValid,
  ROOT_CONTEXT,
  SpanStatusCode,
  trace as otel,
  type AttributeValue,
  type Context,
  type Span,
  type Tracer,
} from "@opentelemetry/api";
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks";
import {
  AlwaysOnSampler,
  BatchSpanProcessor,
  TracerProvider,
  type SpanProcessor,
} from "@opentelemetry/sdk-trace";
import { TracelyExporter } from "./otlp.js";

const SCOPE = { name: "tracely-sdk", version: "0.1.0" };

export interface InitOptions {
  /** Your Tracely API URL. Spans go to `{endpoint}/v1/traces`. */
  endpoint?: string;
  /** An ingest key. */
  apiKey?: string;
  /** The OpenTelemetry service name. Also the agent name when `agent` is not set. */
  serviceName?: string;
  /** The agent every trace is filed under. */
  agent?: string;
  /** For a process that serves exactly one customer, workspace or bot. */
  tenant?: string;
  /** `prod`, `staging`, `ci` or `dev`. Left out: `deployment.environment.name` from
   * `OTEL_RESOURCE_ATTRIBUTES`, or else `prod`. */
  env?: string;
}

export interface TraceOptions {
  agent?: string;
  tenant?: string;
  /** Groups turns into one conversation. */
  conversation?: string;
  /** Position of the turn in the conversation, from 0. */
  turn?: number;
  turnId?: string;
  user?: string;
  traceName?: string;
  env?: string;
  /** The conversation's agent catalog: `{ name, description, tools, ... }`. */
  agents?: Record<string, unknown>[];
  /** The caller's W3C `traceparent` header: spans join that trace instead of starting one. */
  traceparent?: string | null;
  metadata?: Record<string, unknown>;
}

export type SpanType =
  | "span"
  | "generation"
  | "agent"
  | "tool"
  | "chain"
  | "retriever"
  | "thinking"
  | "embedding"
  | "guardrail"
  | "delegate"
  | "skill";

export interface ObserveOptions {
  /** Span name. Defaults to the function's name. */
  name?: string;
  asType?: SpanType;
  /** The model, for a `generation` or `embedding` you call yourself. */
  model?: string;
  captureInput?: boolean;
  captureOutput?: boolean;
}

export interface Usage {
  /** All input tokens, the cached ones included. */
  inputTokens?: number | null;
  /** All output tokens, the reasoning ones included. */
  outputTokens?: number | null;
  thinkingTokens?: number | null;
  cachedTokens?: number | null;
  cacheWriteTokens?: number | null;
}

type Run = Omit<TraceOptions, "traceparent">;
type AnyFunction = (...args: any[]) => any;

let provider: TracerProvider | undefined;
let exporter: TracelyExporter | undefined;
let tracer: Tracer | undefined;
let defaults: Run = {};
let exitHook = false;

const RUN = createContextKey("tracely.run");
// Our own copy of the active context. OpenTelemetry's global context manager may belong to the
// host, be missing (before `init`), or be unreadable: an older `@opentelemetry/api` that
// registered first is refused by ours.
const store = new AsyncLocalStorage<Context>();
/** Spans this SDK created, AI SDK ones included: the only ones it may write to. */
const ours = new WeakSet<object>();

function activeContext(): Context {
  const active = context.active();
  return active === ROOT_CONTEXT ? (store.getStore() ?? active) : active;
}

function runIn<T>(ctx: Context, fn: () => T): T {
  return store.run(ctx, () => context.with(ctx, fn));
}

const runOf = (ctx: Context | undefined) => ctx?.getValue(RUN) as Run | undefined;

/** Runs instrumentation code. Nothing it throws may reach the host application. */
export function guard(fn: () => void): void {
  try {
    fn();
  } catch {
    // a span with a missing attribute is better than a broken request
  }
}

const MAX_OBJECTS = 20_000;

/** `v` as an attribute string. Never throws: a circular object must not fail the host's call. */
export function asString(v: unknown): string {
  if (typeof v === "string") return v;
  const ancestors: unknown[] = [];
  let objects = 0;
  try {
    return (
      JSON.stringify(v, function (this: Record<string, unknown>, key, value: unknown) {
        // `this[key]`, not `value`: a Buffer's own toJSON has already made `value` an array of
        // numbers. Errors and Maps would serialize as `{}`.
        const raw = this[key];
        if (raw instanceof ArrayBuffer || ArrayBuffer.isView(raw)) return `<${raw.byteLength} bytes>`;
        if (raw instanceof Error) return `${raw.name}: ${raw.message}`;
        if (typeof value === "bigint") return String(value);
        if (typeof value !== "object" || value === null) return value;
        // An HTTP request object reaches the whole server. Stop before that costs the host time.
        if (++objects > MAX_OBJECTS) return "[truncated]";
        while (ancestors.length > 0 && ancestors.at(-1) !== this) ancestors.pop();
        if (ancestors.includes(value)) return "[circular]";
        const plain =
          raw instanceof Map ? Object.fromEntries(raw) : raw instanceof Set ? [...raw] : value;
        ancestors.push(plain);
        return plain;
      }) ?? String(v)
    );
  } catch {
    try {
      return String(v);
    } catch {
      return "<unserializable>";
    }
  }
}

const scalar = (v: unknown): AttributeValue =>
  typeof v === "number" || typeof v === "boolean" ? v : asString(v);

/** Stamps the run context on every span as it starts, including spans the AI SDK creates. */
const stamp: SpanProcessor = {
  onStart(span, parent) {
    ours.add(span);
    guard(() => {
      const scoped = runOf(parent) ?? runOf(store.getStore());
      const run: Run = { ...defaults, ...scoped };
      const set = (key: string, v: unknown) => {
        if (v !== undefined && v !== null && v !== "") span.setAttribute(key, scalar(v));
      };
      // Only when somebody chose one: otherwise Tracely reads the resource, then falls back to `prod`.
      set("tracely.env", run.env);
      set("tracely.agent.id", run.agent);
      set("tracely.tenant.id", run.tenant);
      set("tracely.conversation.id", run.conversation);
      set("session.id", run.conversation);
      if (Number.isInteger(run.turn)) set("tracely.turn.index", run.turn);
      set("tracely.turn.id", run.turnId);
      set("tracely.user.id", run.user);
      set("tracely.trace.name", run.traceName);
      set("tracely.agents", run.agents);
      for (const [k, v] of Object.entries(run.metadata ?? {})) set(`tracely.metadata.${k}`, v);
      // An AI SDK agent span repeats the token total of its model calls. Declared as an agent, it
      // is not counted a second time.
      if (span.attributes["gen_ai.operation.name"] === "invoke_agent") {
        set("tracely.observation.type", "AGENT");
      }
      // Set by the CI gate around the agent's own process: it pairs this run with its case.
      set("tracely.replay.run_id", process.env.TRACELY_RUN_ID);
      if (process.env.TRACELY_SAMPLE) set("tracely.sample", true);
      // Under a span of the host's own tracing, which Tracely never receives: this is our root.
      const above = otel.getSpan(parent);
      if (above && !ours.has(above) && !above.spanContext().isRemote) {
        set("tracely.is_app_root", true);
      }
    });
  },
  onEnd() {},
  async forceFlush() {},
  async shutdown() {},
};

/** Starts exporting to Tracely. Call it once at startup, after any OpenTelemetry setup of your
 * own. Calling it again only updates `agent`, `tenant` and `env`. Returns the tracer, for
 * libraries that take one, such as `@ai-sdk/otel`. */
export function init(options: InitOptions = {}): Tracer {
  const { endpoint = "http://localhost:8000", apiKey = "tracely_dev_key", serviceName } = options;
  defaults = {
    env: options.env || defaults.env,
    agent: options.agent || serviceName || defaults.agent,
    tenant: options.tenant || defaults.tenant,
  };
  if (tracer) return tracer;

  // The environment the host already gives its own telemetry. Used when `env` is left out.
  const hostEnv = (process.env.OTEL_RESOURCE_ATTRIBUTES ?? "")
    .split(",")
    .map((pair) => pair.split("=", 2).map((part) => part.trim()))
    .filter(([key, value]) => value && /^deployment\.environment(\.name)?$/.test(key!))
    .map(([key, value]) => [key!, value!]);
  const resource = {
    ...Object.fromEntries(hostEnv),
    "service.name": serviceName ?? "agent",
    "telemetry.sdk.language": "nodejs",
    "telemetry.sdk.name": SCOPE.name,
    "telemetry.sdk.version": SCOPE.version,
  };
  exporter = new TracelyExporter(endpoint, apiKey, resource, SCOPE);
  // A provider of our own, never the global one: the host's tracing keeps working, its HTTP and
  // database spans stay out of Tracely, and its sampling rate does not drop our traces.
  provider = new TracerProvider({
    sampler: new AlwaysOnSampler(),
    spanProcessors: [
      stamp,
      new BatchSpanProcessor({
        exporter,
        scheduledDelayMillis: 2000,
        // Agent spans carry whole conversations, and the backend refuses bodies over 16 MiB.
        maxExportBatchSize: 64,
      }),
    ],
  });
  const created = provider.getTracer(SCOPE.name, SCOPE.version);
  const startSpan = created.startSpan.bind(created);
  // A library whose OpenTelemetry context is empty still nests under our active span.
  created.startSpan = (name, opts, ctx) =>
    startSpan(name, opts, ctx && otel.getSpan(ctx) ? ctx : activeContext());
  tracer = created;
  // A no-op when the host already has a context manager: theirs is then used.
  context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable());
  if (!exitHook) {
    exitHook = true;
    process.once("beforeExit", () => void flush());
  }
  return created;
}

/** Runs `fn` with a run context: every span started inside carries it. Opens no span itself.
 * Nested calls add to the outer one. Returns what `fn` returns. */
export function trace<T>(options: TraceOptions, fn: () => T): T {
  let ctx = activeContext();
  guard(() => {
    const { traceparent, ...fields } = options;
    const outer = runOf(ctx) ?? runOf(store.getStore());
    const own = Object.fromEntries(Object.entries(fields).filter(([, v]) => v != null));
    const metadata = { ...outer?.metadata, ...fields.metadata };
    ctx = ctx.setValue(RUN, { ...outer, ...own, metadata });
    if (!traceparent) return;
    const [, traceId = "", spanId = "", flags = ""] =
      /^(?!ff)[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})(?:-|$)/.exec(traceparent) ?? [];
    const remote = { traceId, spanId, traceFlags: parseInt(flags, 16), isRemote: true };
    if (isSpanContextValid(remote)) ctx = otel.setSpanContext(ctx, remote);
    else console.warn("tracely: unusable traceparent ignored, this run starts its own trace");
  });
  return runIn(ctx, fn);
}

/** A started span and its context, or undefined before `init` (the caller then just runs). */
export function openSpan(name: string, attributes: Record<string, AttributeValue>) {
  if (!tracer) return undefined;
  try {
    const parent = activeContext();
    const span = tracer.startSpan(name, { attributes }, parent);
    return { span, ctx: otel.setSpan(parent, span) };
  } catch {
    return undefined;
  }
}

/** Marks a span failed with what was thrown. */
export function failSpan(span: Span, e: unknown): void {
  guard(() => {
    const err = e instanceof Error ? e : new Error(asString(e));
    span.recordException(err);
    span.setStatus({ code: SpanStatusCode.ERROR, message: err.message || err.name });
  });
}

/** Wraps a function so each call is a span: arguments are the input, the result the output, and
 * an exception marks it failed. Works on sync and async functions and on async generators, which
 * stay open until they are consumed. */
export function observe<F extends AnyFunction>(fn: F, options: ObserveOptions = {}): F {
  const { asType = "span", model, captureInput = true, captureOutput = true } = options;
  const name = options.name || fn.name || "observed";

  function observed(this: unknown, ...args: unknown[]): unknown {
    const opened = openSpan(name, {
      "tracely.observation.type": asType.toUpperCase(),
      ...(model ? { "gen_ai.request.model": model } : {}),
    });
    if (!opened) return fn.apply(this, args);
    const { span, ctx } = opened;
    // JavaScript cannot read parameter names, so one argument is recorded as it is.
    if (captureInput && args.length > 0) {
      setIO({ input: args.length === 1 ? args[0] : { args } }, span);
    }
    const succeed = (output: unknown) => {
      if (captureOutput) setIO({ output }, span);
      span.end();
    };
    const fail = (e: unknown): never => {
      failSpan(span, e);
      span.end();
      throw e;
    };

    let result: any;
    try {
      result = runIn(ctx, () => fn.apply(this, args));
    } catch (e) {
      return fail(e);
    }
    if (Object.prototype.toString.call(result) === "[object AsyncGenerator]") {
      return observeGenerator(result, ctx, succeed, fail);
    }
    // The derived promise, not the original: a lazy query builder runs once per `then`.
    if (typeof result?.then === "function") {
      return result.then((output: unknown) => {
        succeed(output);
        return output;
      }, fail);
    }
    succeed(result);
    return result;
  }
  guard(() => void Object.defineProperty(observed, "name", { value: name }));
  return observed as F;
}

function observeGenerator(
  inner: AsyncGenerator<unknown>,
  ctx: Context,
  succeed: (output: unknown) => void,
  fail: (e: unknown) => never,
): AsyncGenerator<unknown> {
  // ponytail: holds every yielded value until the end. Cap it if someone streams gigabytes.
  const items: unknown[] = [];
  let open = true;
  const step = async (method: "next" | "return" | "throw", arg: unknown) => {
    let result: IteratorResult<unknown>;
    try {
      result = await runIn(ctx, () => inner[method](arg as never));
    } catch (e) {
      if (!open) throw e;
      open = false;
      return fail(e);
    }
    if (open && result.done) {
      open = false;
      succeed(items.every((i) => typeof i === "string") ? items.join("") : items);
    } else if (open) {
      items.push(result.value);
    }
    return result;
  };
  return {
    next: (v?: unknown) => step("next", v),
    return: (v?: unknown) => step("return", v),
    throw: (e?: unknown) => step("throw", e),
    [Symbol.asyncIterator]() {
      return this;
    },
    async [Symbol.asyncDispose]() {
      await this.return(undefined);
    },
  } as AsyncGenerator<unknown>;
}

/** The active span, when it is one of ours. Never the host's: its tracing vendor must not
 * receive prompts. */
function currentSpan(): Span | undefined {
  const span = otel.getSpan(activeContext());
  return span && ours.has(span) ? span : undefined;
}

/** Records a span's input and output. Defaults to the current span, like every `set*` below. */
export function setIO(io: { input?: unknown; output?: unknown }, span = currentSpan()): void {
  guard(() => {
    if (io.input != null) span?.setAttribute("tracely.input", asString(io.input));
    if (io.output != null) span?.setAttribute("tracely.output", asString(io.output));
  });
}

/** Records token counts. Thinking and cached tokens are parts of the two totals, not extra. */
export function setUsage(usage: Usage, span = currentSpan()): void {
  guard(() => {
    for (const [key, n] of [
      ["input_tokens", usage.inputTokens],
      ["output_tokens", usage.outputTokens],
      ["reasoning_tokens", usage.thinkingTokens],
      ["cache_read_input_tokens", usage.cachedTokens],
      ["cache_creation_input_tokens", usage.cacheWriteTokens],
    ] as const) {
      if (Number.isFinite(n)) span?.setAttribute(`gen_ai.usage.${key}`, Math.trunc(n as number));
    }
  });
}

/** Adds searchable metadata to a span. */
export function setMetadata(metadata: Record<string, unknown>, span = currentSpan()): void {
  guard(() => {
    for (const [k, v] of Object.entries(metadata)) {
      if (v != null) span?.setAttribute(`tracely.metadata.${k}`, scalar(v));
    }
  });
}

/** Marks a span failed without throwing. */
export function error(message = "", span = currentSpan()): void {
  guard(() => void span?.setStatus({ code: SpanStatusCode.ERROR, message }));
}

/** Sends what is queued. Resolves within `timeoutMs` and never rejects. */
export async function flush(timeoutMs = 10_000): Promise<void> {
  let timer: NodeJS.Timeout | undefined;
  await Promise.race([
    Promise.allSettled([provider?.forceFlush(), exporter?.forceFlush()]),
    new Promise((resolve) => (timer = setTimeout(resolve, timeoutMs))),
  ]);
  clearTimeout(timer);
}

/** Sends what is queued and stops tracing. `init` starts it again. */
export async function shutdown(timeoutMs = 10_000): Promise<void> {
  const stopping = provider;
  await flush(timeoutMs);
  if (provider === stopping) provider = tracer = undefined;
  // Nothing is left to send unless the flush timed out, and then waiting longer is no help.
  void stopping?.shutdown().catch(() => {});
}
