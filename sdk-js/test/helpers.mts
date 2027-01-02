import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

export interface SentSpan {
  traceId: string;
  spanId: string;
  parentSpanId?: string;
  name: string;
  status: { code: number; message: string };
  attributes: Record<string, any>;
}

type Handler = (body: any, res: ServerResponse, req: IncomingMessage) => void;

/** A real HTTP server on a free port. Every test here goes through real sockets. */
export async function serve(handler: Handler) {
  const server = createServer((req, res) => {
    let raw = "";
    req.on("data", (c) => (raw += c)).on("end", () => handler(JSON.parse(raw || "null"), res, req));
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  return {
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    close: () => {
      server.closeAllConnections();
      server.close();
    },
  };
}

/** Stands in for Tracely: keeps each request body. */
export async function collector() {
  const bodies: any[] = [];
  const headers: IncomingMessage["headers"][] = [];
  const server = await serve((body, res, req) => {
    bodies.push(body);
    headers.push(req.headers);
    res.end("{}");
  });
  const decode = (v: any): any =>
    v.arrayValue ? v.arrayValue.values.map(decode) : v.intValue ? Number(v.intValue) : Object.values(v)[0];
  return {
    ...server,
    bodies,
    headers,
    spans: (): SentSpan[] =>
      bodies.flatMap((b) =>
        b.resourceSpans[0].scopeSpans[0].spans.map((s: any) => ({
          ...s,
          attributes: Object.fromEntries(s.attributes.map((a: any) => [a.key, decode(a.value)])),
        })),
      ),
    clear: () => void (bodies.length = 0),
  };
}

export const json = (res: ServerResponse, body: unknown, status = 200) => {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
};

export const sse = (res: ServerResponse, events: any[], done = false) => {
  res.writeHead(200, { "content-type": "text/event-stream" });
  for (const e of events) {
    res.write(`${e.type ? `event: ${e.type}\n` : ""}data: ${JSON.stringify(e)}\n\n`);
  }
  res.end(done ? "data: [DONE]\n\n" : "");
};

/** What the OpenAI and Anthropic APIs answer, including a tool call split over stream chunks. */
export function fakeProvider() {
  const chunk = (delta: object, rest: object = {}) => ({
    id: "c1", object: "chat.completion.chunk", created: 1, model: "gpt-5.4-mini",
    choices: [{ index: 0, delta, finish_reason: null, ...rest }],
  });
  const chatUsage = {
    prompt_tokens: 20, completion_tokens: 9, total_tokens: 29,
    prompt_tokens_details: { cached_tokens: 5 },
    completion_tokens_details: { reasoning_tokens: 4 },
  };
  const claudeUsage = { input_tokens: 10, output_tokens: 7, cache_read_input_tokens: 30, cache_creation_input_tokens: 2 };
  const toolUse = { type: "tool_use", id: "tu_1", name: "get_weather", input: { city: "Oslo" } };
  const responseBody = {
    id: "r1", object: "response", created_at: 1, model: "gpt-5.4-mini", status: "completed", error: null,
    output: [
      { type: "reasoning", id: "rs1", summary: [{ type: "summary_text", text: "need weather" }] },
      { type: "message", id: "m1", role: "assistant", status: "completed", content: [{ type: "output_text", text: "Checking.", annotations: [] }] },
      { type: "function_call", id: "fc1", call_id: "call_9", name: "get_weather", arguments: '{"city":"Oslo"}', status: "completed" },
    ],
    usage: { input_tokens: 11, output_tokens: 6, total_tokens: 17, input_tokens_details: { cached_tokens: 0 }, output_tokens_details: { reasoning_tokens: 2 } },
  };

  return serve((body, res, req) => {
    if (body.model === "boom") return json(res, { error: { message: "bad key", type: "invalid_request_error" } }, 401);
    const path = req.url ?? "";
    if (path.includes("/chat/completions")) {
      if (!body.stream) {
        return json(res, {
          id: "c1", object: "chat.completion", created: 1, model: "gpt-5.4-mini",
          choices: [{ index: 0, finish_reason: "tool_calls", message: {
            role: "assistant", content: body.response_format ? '{"ok":true}' : null, refusal: null,
            ...(body.response_format ? {} : { tool_calls: [{ id: "call_1", type: "function", function: { name: "get_weather", arguments: '{"city":"Oslo"}' } }] }),
          } }],
          usage: chatUsage,
        });
      }
      return sse(res, [
        chunk({ role: "assistant", content: "" }),
        chunk({ content: "Hel" }),
        chunk({ content: "lo" }),
        chunk({ tool_calls: [{ index: 0, id: "call_1", type: "function", function: { name: "get_weather", arguments: '{"ci' } }] }),
        chunk({ tool_calls: [{ index: 0, function: { arguments: 'ty":"Oslo"}' } }] }),
        chunk({}, { finish_reason: "tool_calls" }),
        { ...chunk({}), choices: [], usage: chatUsage },
      ], true);
    }
    if (path.includes("/responses")) {
      if (!body.stream) return json(res, responseBody);
      const message = responseBody.output[1];
      return sse(res, [
        { type: "response.created", sequence_number: 0, response: { ...responseBody, status: "in_progress", output: [] } },
        { type: "response.output_item.added", sequence_number: 1, output_index: 0, item: { ...message, content: [] } },
        { type: "response.content_part.added", sequence_number: 2, output_index: 0, content_index: 0, item_id: "m1", part: { type: "output_text", text: "", annotations: [] } },
        { type: "response.output_text.delta", sequence_number: 3, output_index: 0, content_index: 0, item_id: "m1", delta: "Checking." },
        { type: "response.completed", sequence_number: 4, response: responseBody },
      ]);
    }
    const message = { id: "msg_1", type: "message", role: "assistant", model: "claude-sonnet-5-6", stop_sequence: null };
    if (!body.stream) {
      return json(res, {
        ...message, stop_reason: "tool_use", usage: claudeUsage,
        content: [{ type: "text", text: "Checking." }, toolUse],
      });
    }
    return sse(res, [
      { type: "message_start", message: { ...message, content: [], stop_reason: null, usage: { ...claudeUsage, output_tokens: 1 } } },
      { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } },
      { type: "content_block_delta", index: 0, delta: { type: "text_delta", text: "Check" } },
      { type: "content_block_delta", index: 0, delta: { type: "text_delta", text: "ing." } },
      { type: "content_block_stop", index: 0 },
      { type: "content_block_start", index: 1, content_block: { ...toolUse, input: {} } },
      { type: "content_block_delta", index: 1, delta: { type: "input_json_delta", partial_json: '{"city":' } },
      { type: "content_block_delta", index: 1, delta: { type: "input_json_delta", partial_json: '"Oslo"}' } },
      { type: "content_block_stop", index: 1 },
      { type: "message_delta", delta: { stop_reason: "tool_use", stop_sequence: null }, usage: { output_tokens: 7 } },
      { type: "message_stop" },
    ]);
  });
}
