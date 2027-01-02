/** OTLP/HTTP JSON export with the built-in `fetch`.
 *
 * Not `@opentelemetry/exporter-trace-otlp-http`: that one merges the host's
 * `OTEL_EXPORTER_OTLP_HEADERS` into every request, which would send another vendor's API key to
 * Tracely, and it brings the metrics and logs SDKs with it. */
import type { Attributes, AttributeValue, HrTime } from "@opentelemetry/api";
import type { ReadableSpan, SpanExporter } from "@opentelemetry/sdk-trace";

const TIMEOUT_MS = 10_000;
const RETRY_DELAYS_MS = [500, 1000];
const RETRYABLE = new Set([429, 502, 503, 504]);

/** Nanoseconds do not fit in a JS number, so OTLP/JSON carries them as decimal strings. */
const nanos = ([seconds, ns]: HrTime): string => `${seconds}${String(ns).padStart(9, "0")}`;

// Half an emoji (`text.slice(0, 100)`) is a legal JS string and an illegal protobuf one. The
// backend would refuse the whole batch because of it.
const text = (s: string): string => s.toWellFormed();

function anyValue(v: AttributeValue | null | undefined): object {
  if (typeof v === "string") return { stringValue: text(v) };
  if (typeof v === "boolean") return { boolValue: v };
  if (typeof v === "number") {
    if (Number.isSafeInteger(v)) return { intValue: String(v) };
    return { doubleValue: Number.isFinite(v) ? v : String(v) };
  }
  if (Array.isArray(v)) return { arrayValue: { values: v.map(anyValue) } };
  return {};
}

const keyValues = (attrs: Attributes | undefined): object[] =>
  Object.entries(attrs ?? {}).map(([key, v]) => ({ key: text(key), value: anyValue(v) }));

function spanJson(span: ReadableSpan): object {
  const { traceId, spanId } = span.spanContext();
  return {
    // Hex of exactly 32 and 16 characters, as the OTLP/JSON spec says. Any other hex would be
    // read as base64 by the backend and become an id nothing can look up.
    traceId,
    spanId,
    parentSpanId: span.parentSpanContext?.spanId,
    name: text(span.name),
    kind: span.kind + 1, // the API enum starts at 0, the OTLP one keeps 0 for "unspecified"
    startTimeUnixNano: nanos(span.startTime),
    endTimeUnixNano: nanos(span.endTime),
    attributes: keyValues(span.attributes),
    events: span.events.map((e) => ({
      name: text(e.name),
      timeUnixNano: nanos(e.time),
      attributes: keyValues(e.attributes),
    })),
    status: { code: span.status.code, message: text(span.status.message ?? "") },
  };
}

export class TracelyExporter implements SpanExporter {
  readonly #url: string;
  readonly #apiKey: string;
  readonly #resource: Attributes;
  readonly #scope: { name: string; version: string };
  readonly #inFlight = new Set<Promise<void>>();
  #warned = false;

  constructor(
    endpoint: string,
    apiKey: string,
    resource: Attributes,
    scope: { name: string; version: string },
  ) {
    this.#url = `${endpoint.replace(/\/+$/, "")}/v1/traces`;
    this.#apiKey = apiKey;
    this.#resource = resource;
    this.#scope = scope;
  }

  export(spans: ReadableSpan[], done: Parameters<SpanExporter["export"]>[1]): void {
    const sending = this.#send(spans);
    this.#inFlight.add(sending);
    const settled = () => this.#inFlight.delete(sending);
    sending.then(settled, settled);
    sending.then(
      () => done({ code: 0 }),
      (error: Error) => {
        // OpenTelemetry only logs export failures to a logger nobody installs. Say it once.
        if (!this.#warned) {
          this.#warned = true;
          const cause = error.cause instanceof Error ? ` (${error.cause.message})` : "";
          console.warn(`tracely: spans could not be sent to ${this.#url}: ${error.message}${cause}`);
        }
        done({ code: 1, error });
      },
    );
  }

  async #send(spans: ReadableSpan[]): Promise<void> {
    const body = JSON.stringify({
      resourceSpans: [
        {
          resource: { attributes: keyValues(this.#resource) },
          scopeSpans: [{ scope: this.#scope, spans: spans.map(spanJson) }],
        },
      ],
    });
    const signal = AbortSignal.timeout(TIMEOUT_MS); // one deadline for all the attempts
    for (let attempt = 0; ; attempt++) {
      const delay = RETRY_DELAYS_MS[attempt];
      let failure: Error;
      try {
        const res = await fetch(this.#url, {
          method: "POST",
          headers: {
            "content-type": "application/json",
            authorization: `Bearer ${this.#apiKey}`,
          },
          body,
          signal,
          // Next.js patches `fetch` and may otherwise cache it. Not in Node's own types.
          ...{ cache: "no-store" },
        });
        await res.body?.cancel();
        if (res.ok) return;
        failure = new Error(`HTTP ${res.status}`);
        if (!RETRYABLE.has(res.status)) throw failure;
      } catch (e) {
        failure = e as Error;
        if (/^HTTP /.test(failure.message) || signal.aborted) throw failure;
      }
      if (delay === undefined) throw failure;
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }

  /** Waits for the requests already on their way, which `BatchSpanProcessor.forceFlush` does not:
   * a serverless function would be frozen in the middle of one. */
  async forceFlush(): Promise<void> {
    await Promise.allSettled(this.#inFlight);
  }
  async shutdown(): Promise<void> {}
}
