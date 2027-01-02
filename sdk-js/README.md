# Tracely SDK for TypeScript

Traces AI agents on Node.js and sends the spans to Tracely (OTLP/JSON over HTTP, `POST /v1/traces`). Node 22.15 or later, ES modules and CommonJS. Not published to npm yet.

```ts
import OpenAI from "openai";
import { init, observe, shutdown, trace, wrapOpenAI } from "@tracely/sdk";

init({ endpoint: "http://localhost:8000", apiKey: "tracely_dev_key", agent: "support", env: "prod" });

const openai = wrapOpenAI(new OpenAI());
const lookup = observe(async (id: string) => db.orders.find(id), { name: "lookup_order", asType: "tool" });
const agent = observe(async function support(question: string) { /* … */ }, { asType: "agent" });

await trace({ conversation: "conv-1", turn: 0, user: "u_7" }, () => agent("Where is my order?"));
await shutdown();
```

The guide, with the Vercel AI SDK setup, is [docs/pages/typescript.mdx](../docs/pages/typescript.mdx).

## API

| Function | Does |
|---|---|
| `init({ endpoint, apiKey, serviceName, agent, tenant, env })` | Starts exporting. Returns the OpenTelemetry tracer. Later calls only change `agent`, `tenant` and `env`. |
| `trace({ agent, tenant, conversation, turn, turnId, user, traceName, env, agents, traceparent, metadata }, fn)` | Runs `fn` with context stamped on every span inside. Opens no span. |
| `observe(fn, { name, asType, model, captureInput, captureOutput })` | Returns `fn`, traced. Sync, async and async generators. |
| `wrapOpenAI(client)` | Traces `chat.completions` and `responses` on this instance. |
| `wrapAnthropic(client)` | Traces `messages` and `beta.messages` on this instance. |
| `setIO`, `setUsage`, `setMetadata`, `error` | Write to the current span, or to the one passed last. |
| `flush(timeoutMs)`, `shutdown(timeoutMs)` | Send what is queued. Never throw. |

## Behavior to know

- **`env` defaults to `prod`** and is always sent as `tracely.env`, which wins over OpenTelemetry's `deployment.environment`. The SDK does not read `OTEL_RESOURCE_ATTRIBUTES`, so pass `env` outside production.
- **Your own OpenTelemetry is left alone.** The SDK has its own provider, so your spans don't reach Tracely and prompts don't reach your vendor. Call `init` after your own setup, because both share one context manager.
- **Failures stay here.** Exports have a 10-second limit including two retries, then the batch is dropped. The first failure logs a warning, later ones are silent. A full queue drops spans and doesn't block.
- **Chat streams on OpenAI** need `stream_options: { include_usage: true }` to report tokens.
- **`client.withOptions()`** returns an unwrapped client.
- **No redaction yet.** Use `captureInput: false` and `captureOutput: false` on `observe`. The client wrappers always record messages.

Tested with OpenAI 7, Anthropic 1 and AI SDK 7. The wrapper tests were also run by hand on OpenAI 4 to 6 and Anthropic 0.39, 0.60 and 0.137.

## Runtime dependencies

| Package | Why |
|---|---|
| `@opentelemetry/api` | The span and context types the AI SDK and your own tracing share. |
| `@opentelemetry/sdk-trace` | Spans, and the batching that keeps export off the request path. |
| `@opentelemetry/context-async-hooks` | Carries the active span across `await`. |

The exporter is ours ([src/otlp.ts](src/otlp.ts)). The official one also reads `OTEL_EXPORTER_OTLP_HEADERS`, which would send another vendor's key to Tracely.

## Development

```bash
pnpm install
pnpm typecheck
pnpm test        # builds, then tests over real local sockets
pnpm example     # a full agent, no OpenAI key needed
```

`test/capture.json` is what the SDK really sends. `backend/tests/test_ts_sdk_capture.py` reads it with the backend's own parser. After a deliberate change, run `UPDATE_CAPTURE=1 pnpm test`, then that test.
