/** Drop-in tracing for one OpenAI or Anthropic client. Only the instance you pass is changed, and
 * neither SDK is imported here, so neither is a dependency. */
import type { AttributeValue, Span } from "@opentelemetry/api";
import { asString, failSpan, guard, openSpan, setIO, setUsage, type Usage } from "./core.js";

/** What one finished call is worth recording. */
interface Captured {
  output: Record<string, unknown>;
  toolCalls: string[];
  usage?: Usage;
  /** Why the provider itself says the call failed, when it did so without throwing. */
  failure?: string;
}

interface Api {
  input: (body: any) => unknown;
  /** Reads a complete response. */
  capture: (response: any) => Captured;
  /** Rebuilds a complete response from stream events. `add` returns true on answer content. */
  collect: () => { add: (event: any) => boolean; response: () => any };
}

const REQUEST_ATTRIBUTES = {
  temperature: "temperature",
  top_p: "top_p",
  max_tokens: "max_tokens",
  max_completion_tokens: "max_tokens",
  max_output_tokens: "max_tokens",
  frequency_penalty: "frequency_penalty",
  presence_penalty: "presence_penalty",
  seed: "seed",
} as const;

/** Traces an OpenAI client: `chat.completions` and `responses`, streamed or not, and the helpers
 * built on them (`parse`, `stream`, `runTools`). Returns the same client. */
export function wrapOpenAI<T extends object>(client: T): T {
  const c = client as any;
  wrapCreate(() => c.chat.completions, CHAT);
  wrapCreate(() => c.responses, RESPONSES);
  return client;
}

/** Traces an Anthropic client: `messages` and `beta.messages`, streamed or not. Returns the same
 * client. */
export function wrapAnthropic<T extends object>(client: T): T {
  const c = client as any;
  wrapCreate(() => c.messages, MESSAGES);
  wrapCreate(() => c.beta.messages, MESSAGES);
  return client;
}

const WRAPPED = Symbol.for("tracely.wrapped");

function wrapCreate(find: () => any, api: Api): void {
  guard(() => {
    const resource = find();
    const original = resource?.create;
    if (typeof original !== "function" || original[WRAPPED]) return;
    const create = function (this: unknown, body: any, ...rest: unknown[]): unknown {
      const call = startCall(body, api);
      if (!call) return original.call(this, body, ...rest);
      let result: unknown;
      try {
        result = original.call(this, body, ...rest);
      } catch (e) {
        call.fail(e);
        throw e;
      }
      return follow(result, call);
    };
    Object.assign(create, { [WRAPPED]: true });
    resource.create = create;
  });
}

class Call {
  #ended = false;
  readonly #span: Span;
  readonly api: Api;

  constructor(span: Span, api: Api) {
    this.#span = span;
    this.api = api;
  }

  /** The first answer content arrived: what came before is waiting and reasoning. */
  answering(): void {
    // A string, because epoch nanoseconds do not fit in a JS number.
    this.#span.setAttribute("tracely.completion_start_time", `${Date.now()}000000`);
  }

  /** Ends the span, with the response when there is one. Only the first end counts. */
  end(response?: unknown, error?: unknown): void {
    if (this.#ended) return;
    this.#ended = true;
    guard(() => {
      if (response == null) return;
      const { output, toolCalls, usage, failure } = this.api.capture(response);
      setIO({ output }, this.#span);
      if (toolCalls.length > 0) this.#span.setAttribute("tracely.tool_calls", toolCalls);
      if (usage) setUsage(usage, this.#span);
      if (failure) failSpan(this.#span, failure);
    });
    if (error !== undefined) failSpan(this.#span, error);
    guard(() => this.#span.end());
  }

  fail(error: unknown): void {
    this.end(undefined, error ?? "unknown error");
  }
}

function startCall(body: any, api: Api): Call | undefined {
  const model = typeof body?.model === "string" ? body.model : "";
  const attributes: Record<string, AttributeValue> = { "gen_ai.operation.name": "chat" };
  if (model) attributes["gen_ai.request.model"] = model;
  for (const [param, name] of Object.entries(REQUEST_ATTRIBUTES)) {
    if (typeof body?.[param] === "number") attributes[`gen_ai.request.${name}`] = body[param];
  }
  const span = openSpan(model || "llm", attributes)?.span;
  if (!span) return undefined;
  guard(() => setIO({ input: api.input(body) }, span));
  return new Call(span, api);
}

/** Watches the promise `create` returned.
 *
 * Both SDKs return a lazy `APIPromise`: awaiting it reads the response body, while `asResponse()`
 * leaves the body to the caller. A plain `.then` here would read a body the caller wants raw, so
 * this goes through `_thenUnwrap`, the step both SDKs build `parse()` and `stream()` on. */
function follow(result: any, call: Call): unknown {
  const failed = (e: unknown): never => {
    call.fail(e);
    throw e;
  };
  if (typeof result?._thenUnwrap === "function") {
    let parsing = false;
    const followed = result._thenUnwrap((response: unknown) => settle(response, call));
    guard(() => {
      const { then, asResponse, withResponse } = followed;
      // A body that cannot be read never reaches the step above.
      followed.then = (ok: any, failure: any) => {
        parsing = true;
        return then.call(followed, ok, (e: unknown) => {
          call.fail(e);
          if (failure) return failure(e);
          throw e;
        });
      };
      followed.withResponse = () => {
        parsing = true; // and it may use `asResponse()` below
        return withResponse.call(followed);
      };
      followed.asResponse = () =>
        asResponse.call(followed).then((response: unknown) => {
          if (!parsing) call.end();
          return response;
        }, failed);
      // Rejected requests, for callers that go on to derive another promise (`parse()`).
      result.responsePromise?.then(undefined, (e: unknown) => call.fail(e));
    });
    return followed;
  }
  // Another client with the same shape, or a test double.
  if (typeof result?.then === "function") {
    return result.then((response: unknown) => settle(response, call), failed);
  }
  return settle(result, call);
}

function settle(response: any, call: Call): unknown {
  if (typeof response?.[Symbol.asyncIterator] !== "function") {
    call.end(response);
    return response;
  }
  // Same stream object, so `tee()`, `controller` and `instanceof` keep working.
  let recording = false;
  const hook = (key: PropertyKey) => {
    const open = response[key];
    if (typeof open !== "function") return;
    const value = () => {
      if (recording) return open.call(response);
      recording = true; // before `open`, which may go through the other hook
      return record(open.call(response), call);
    };
    Object.defineProperty(response, key, { configurable: true, writable: true, value });
  };
  guard(() => hook(Symbol.asyncIterator));
  // Before version 7, OpenAI's `tee()` reads this field and not the iterator above.
  guard(() => hook("iterator"));
  return response;
}

/** Passes a stream through untouched and ends the span when it is done, broken or abandoned. */
function record(inner: AsyncIterator<unknown>, call: Call): AsyncIterableIterator<unknown> {
  const collector = call.api.collect();
  let answering = false;
  const finish = (error?: unknown) => {
    let response: unknown;
    guard(() => {
      response = collector.response();
    });
    call.end(response, error);
  };
  return {
    async next(...args) {
      let result: IteratorResult<unknown>;
      try {
        result = await inner.next(...args);
      } catch (e) {
        finish(e ?? "unknown error");
        throw e;
      }
      if (result.done) finish();
      else {
        guard(() => {
          if (collector.add(result.value) && !answering) {
            answering = true;
            call.answering();
          }
        });
      }
      return result;
    },
    async return(value) {
      finish();
      return (await inner.return?.(value)) ?? { done: true, value };
    },
    async throw(e) {
      finish(e ?? "unknown error");
      if (inner.throw) return inner.throw(e);
      throw e;
    },
    [Symbol.asyncIterator]() {
      return this;
    },
  };
}

const call = (id: unknown, name: unknown, args: unknown) => ({
  id,
  type: "function",
  function: { name, arguments: typeof args === "string" ? args : asString(args ?? {}) },
});

// ── OpenAI chat completions ──────────────────────────────────────────────────

const CHAT: Api = {
  input: (body) => body.messages,
  capture(response) {
    const choice = response.choices?.[0];
    const message = choice?.message ?? {};
    const reasoning = message.reasoning_content ?? message.reasoning;
    const toolCalls = (message.tool_calls ?? []).map((t: any) =>
      // A custom tool takes free text. Recorded in the function shape evaluators already read.
      t.type === "custom" ? call(t.id, t.custom?.name, t.custom?.input) : t,
    );
    const u = response.usage;
    return {
      output: {
        role: message.role ?? "assistant",
        content: message.content ?? message.refusal ?? null,
        ...(reasoning ? { reasoning } : {}),
        ...(toolCalls.length > 0 ? { tool_calls: toolCalls } : {}),
        ...(choice?.finish_reason ? { finish_reason: choice.finish_reason } : {}),
      },
      toolCalls: toolCalls.map((t: any) => t.function?.name).filter(Boolean),
      usage: u && {
        inputTokens: u.prompt_tokens,
        outputTokens: u.completion_tokens,
        thinkingTokens: u.completion_tokens_details?.reasoning_tokens,
        cachedTokens: u.prompt_tokens_details?.cached_tokens,
      },
    };
  },
  collect() {
    const toolCalls: any[] = [];
    let content = "";
    let reasoning = "";
    let finish_reason: unknown;
    let usage: unknown;
    return {
      add(chunk) {
        usage = chunk.usage ?? usage;
        // ponytail: with n > 1 only the first choice is recorded, as in the Python SDK.
        const choice = chunk.choices?.find((c: any) => (c.index ?? 0) === 0);
        if (!choice) return false;
        finish_reason = choice.finish_reason ?? finish_reason;
        const delta = choice.delta ?? {};
        content += delta.content ?? delta.refusal ?? "";
        reasoning += delta.reasoning_content ?? delta.reasoning ?? "";
        for (const t of delta.tool_calls ?? []) {
          const kind = t.custom ? "custom" : "function";
          const part = kind === "custom" ? "input" : "arguments";
          const whole = (toolCalls[t.index] ??= { type: kind, [kind]: { name: "", [part]: "" } });
          if (t.id) whole.id = t.id;
          if (t[kind]?.name) whole[kind].name = t[kind].name;
          whole[kind][part] += t[kind]?.[part] ?? "";
        }
        return Boolean(delta.content || delta.refusal || delta.tool_calls?.length);
      },
      response: () => ({
        choices: [
          {
            message: {
              role: "assistant",
              content: content || null,
              reasoning,
              tool_calls: toolCalls.filter(Boolean),
            },
            finish_reason,
          },
        ],
        usage,
      }),
    };
  },
};

// ── OpenAI responses ─────────────────────────────────────────────────────────

/** One Responses API item in the chat shape the rest of Tracely reads. */
function responseItem(item: any): unknown {
  if (item?.type === "function_call") {
    const tool_calls = [call(item.call_id, item.name, item.arguments)];
    return { role: "assistant", content: null, tool_calls };
  }
  if (item?.type === "custom_tool_call") {
    const tool_calls = [call(item.call_id, item.name, item.input)];
    return { role: "assistant", content: null, tool_calls };
  }
  if (item?.type === "function_call_output" || item?.type === "custom_tool_call_output") {
    return { role: "tool", tool_call_id: item.call_id, content: item.output };
  }
  return item;
}

const RESPONSES: Api = {
  input(body) {
    const items = Array.isArray(body.input)
      ? body.input.map(responseItem)
      : body.input != null
        ? [{ role: "user", content: body.input }]
        : [];
    return body.instructions ? [{ role: "system", content: body.instructions }, ...items] : items;
  },
  capture(response) {
    const items: any[] = response.output ?? [];
    const text = items
      .filter((i) => i.type === "message")
      .flatMap((i) => i.content ?? [])
      .map((part) => part.text ?? part.refusal ?? "")
      .join("");
    const reasoning = items
      .filter((i) => i.type === "reasoning")
      .flatMap((i) => i.summary ?? [])
      .map((part) => part.text ?? "")
      .join("\n");
    const tool_calls = items.flatMap((i) => (responseItem(i) as any)?.tool_calls ?? []);
    const u = response.usage;
    return {
      output: {
        role: "assistant",
        content: text || null,
        ...(reasoning ? { reasoning } : {}),
        ...(tool_calls.length > 0 ? { tool_calls } : {}),
        ...(response.status ? { finish_reason: response.status } : {}),
      },
      toolCalls: tool_calls.map((t) => t.function.name).filter(Boolean),
      usage: u && {
        inputTokens: u.input_tokens,
        outputTokens: u.output_tokens,
        thinkingTokens: u.output_tokens_details?.reasoning_tokens,
        cachedTokens: u.input_tokens_details?.cached_tokens,
      },
      failure:
        response.status === "failed" ? (response.error?.message ?? "response failed") : undefined,
    };
  },
  collect() {
    let final: any;
    let text = "";
    return {
      add(event) {
        // The closing event carries the whole response, usage included.
        if (/^response\.(completed|incomplete|failed)$/.test(event.type)) final = event.response;
        if (event.type !== "response.output_text.delta") {
          return event.type === "response.function_call_arguments.delta";
        }
        text += event.delta ?? "";
        return true;
      },
      response: () =>
        final ?? { output: [{ type: "message", content: [{ type: "output_text", text }] }] },
    };
  },
};

// ── Anthropic messages ───────────────────────────────────────────────────────

const MESSAGES: Api = {
  // The system prompt is a field of its own. In front, the input reads as one conversation.
  input: (body) =>
    body.system && Array.isArray(body.messages)
      ? [{ role: "system", content: body.system }, ...body.messages]
      : body.messages,
  capture(response) {
    const blocks: any[] = response.content ?? [];
    const u = response.usage;
    return {
      output: {
        role: "assistant",
        content: blocks.map((b) => (b.type === "thinking" ? { type: b.type, thinking: b.thinking } : b)),
        ...(response.stop_reason ? { stop_reason: response.stop_reason } : {}),
      },
      toolCalls: blocks
        .filter((b) => b.type === "tool_use" || b.type === "server_tool_use")
        .map((b) => b.name),
      usage: u && {
        // Anthropic counts cached tokens beside `input_tokens`. Tracely prices them as part of it.
        inputTokens:
          (u.input_tokens ?? 0) +
          (u.cache_read_input_tokens ?? 0) +
          (u.cache_creation_input_tokens ?? 0),
        outputTokens: u.output_tokens,
        thinkingTokens: u.output_tokens_details?.thinking_tokens,
        cachedTokens: u.cache_read_input_tokens,
        cacheWriteTokens: u.cache_creation_input_tokens,
      },
    };
  },
  collect() {
    const content: any[] = [];
    const json: string[] = [];
    let stop_reason: unknown;
    let usage: Record<string, unknown> | undefined;
    const addUsage = (next: Record<string, unknown> | undefined) => {
      const known = Object.entries(next ?? {}).filter(([, v]) => v != null);
      if (known.length > 0) usage = { ...usage, ...Object.fromEntries(known) };
    };
    return {
      add(event) {
        const i = event.index;
        switch (event.type) {
          case "message_start":
            addUsage(event.message?.usage);
            return false;
          case "content_block_start":
            content[i] = { ...event.content_block };
            return false;
          case "content_block_delta": {
            const { delta } = event;
            if (delta.type === "text_delta") content[i].text += delta.text;
            else if (delta.type === "thinking_delta") content[i].thinking += delta.thinking;
            else if (delta.type === "input_json_delta") json[i] = (json[i] ?? "") + delta.partial_json;
            return delta.type === "text_delta" || delta.type === "input_json_delta";
          }
          case "message_delta":
            stop_reason = event.delta?.stop_reason;
            addUsage(event.usage); // cumulative, so the last one wins
            return false;
          default:
            return false;
        }
      },
      response: () => ({
        content: content.map((block, i) => {
          if (!json[i]) return block;
          try {
            return { ...block, input: JSON.parse(json[i]) };
          } catch {
            return { ...block, input: json[i] }; // cut off mid-argument
          }
        }),
        stop_reason,
        usage,
      }),
    };
  },
};
