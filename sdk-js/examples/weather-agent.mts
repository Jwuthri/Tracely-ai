// A two-turn agent with one tool, traced with the OpenAI wrapper.
//
//   pnpm install && pnpm example
//
// The model's replies are scripted below, so it needs no OpenAI key. `LIVE=1 pnpm example` calls
// OpenAI for real, with your OPENAI_API_KEY. Spans go to TRACELY_ENDPOINT (http://localhost:8000
// by default) with TRACELY_API_KEY.
import OpenAI from "openai";
import { init, observe, shutdown, trace, wrapOpenAI } from "@tracely/sdk";

const MODEL = "gpt-5.4-mini";

init({
  endpoint: process.env.TRACELY_ENDPOINT,
  apiKey: process.env.TRACELY_API_KEY,
  agent: "weather-agent",
  env: "dev",
});

const openai = wrapOpenAI(
  process.env.LIVE ? new OpenAI() : new OpenAI({ apiKey: "none", fetch: scripted }),
);

const getWeather = observe(async ({ city }: { city: string }) => ({ city, temp_c: 3 }), {
  name: "get_weather",
  asType: "tool",
});

const tools: OpenAI.ChatCompletionTool[] = [
  {
    type: "function",
    function: {
      name: "get_weather",
      description: "Current weather in a city",
      parameters: { type: "object", properties: { city: { type: "string" } }, required: ["city"] },
    },
  },
];

const messages: OpenAI.ChatCompletionMessageParam[] = [];
const agent = observe(
  async function weatherAgent(question: string) {
    messages.push({ role: "user", content: question });
    for (let step = 0; step < 5; step++) {
      const reply = await openai.chat.completions.create({ model: MODEL, messages, tools });
      const { message } = reply.choices[0]!;
      messages.push(message);
      if (!message.tool_calls?.length) return message.content;
      for (const call of message.tool_calls) {
        if (call.type !== "function") continue;
        const weather = await getWeather(JSON.parse(call.function.arguments));
        messages.push({ role: "tool", tool_call_id: call.id, content: JSON.stringify(weather) });
      }
    }
    return "I could not finish.";
  },
  { asType: "agent" },
);

const conversation = `weather-${Date.now()}`;
for (const [turn, question] of ["Weather in Oslo?", "And in Bergen?"].entries()) {
  const answer = await trace({ conversation, turn, user: "demo-user" }, () => agent(question));
  console.log(`> ${question}\n${answer}`);
}
await shutdown();

/** Stands in for the OpenAI API: asks for the tool, then answers from its result. */
async function scripted(_url: unknown, request?: RequestInit): Promise<Response> {
  const { messages } = JSON.parse(String(request?.body));
  const last = messages.at(-1);
  const asked = messages.findLast((m: { role: string }) => m.role === "user").content;
  const city = /in (\w+)/.exec(asked)?.[1];
  const message =
    last.role === "tool"
      ? { role: "assistant", content: `It is ${JSON.parse(last.content).temp_c} °C in ${city}.` }
      : {
          role: "assistant",
          content: null,
          tool_calls: [
            { id: "call_1", type: "function", function: { name: "get_weather", arguments: JSON.stringify({ city }) } },
          ],
        };
  return Response.json({
    id: "scripted", object: "chat.completion", created: 0, model: MODEL,
    choices: [{ index: 0, message, finish_reason: last.role === "tool" ? "stop" : "tool_calls" }],
    usage: { prompt_tokens: 40, completion_tokens: 12, total_tokens: 52 },
  });
}
