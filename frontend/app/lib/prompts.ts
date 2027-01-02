import type { SpanOut } from "./api";
import type { Example } from "./datasets";

export type PromptMessage = {
  role: "system" | "developer" | "user" | "assistant" | "tool";
  content?: string;
  name?: string;
  tool_call_id?: string;
  tool_calls?: Record<string, unknown>[];
};
export type PromptSettings = {
  temperature?: number;
  top_p?: number;
  max_tokens?: number;
  seed?: number;
  reasoning_effort?: string;
};
export type PromptContent = {
  messages: PromptMessage[];
  model: string;
  settings: PromptSettings;
  tools: Record<string, unknown>[];
};
export type PromptSummary = { name: string; version: number; updated_at: string; labels: Record<string, number> };
export type PromptInfo = { version: number; note: string; author: string; created_at: string; labels: string[] };
export type PromptSnapshot = PromptContent & PromptInfo & { name: string; variables: string[] };
/** One playground column. The origin is kept by the server only while the words are unchanged. */
export type Variant = PromptContent & { prompt_name?: string | null; prompt_version?: number | null };

export type Cell = {
  position: number;
  output?: string;
  tool_calls?: unknown[];
  finish_reason?: string;
  latency_ms?: number;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
  error?: string;
  passed?: boolean | null;
};
export type PlaygroundRun = {
  id: string;
  status: "RUNNING" | "DONE" | "CANCELLED" | "BUDGET" | "ERROR";
  error: string | null;
  total: number;
  budget_usd: number;
  spend_usd: number;
  experiments: string[] | null;
  variants: Variant[];
  rows: Example[];
  dataset: { name: string; version: number } | null;
  check: "none" | "exact" | "contains";
  cells: Cell[];
};
export type Quote = { cells: number; estimated_usd: number | null; problem: string };

export const promptHref = (name: string, version?: number | string) =>
  "/prompts?" + new URLSearchParams({ name, ...(version ? { version: String(version) } : {}) });
export const playgroundHref = (name: string, ...versions: number[]) =>
  "/prompts/playground?" + new URLSearchParams([["name", name], ...versions.map((v) => ["version", String(v)])]);

/** `{{name}}` placeholders in order of appearance. Same rule as `tracely_sdk.prompts.variables`. */
export function variables(messages: PromptMessage[]): string[] {
  const found = messages.flatMap((m) =>
    [...(m.content ?? "").matchAll(/\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g)].map((x) => x[1])
  );
  return [...new Set(found)];
}

/** One column's finished cells: what its header reports. Averages leave out failed calls. */
export function columnStats(run: PlaygroundRun, column: number) {
  const cells = run.cells.filter((c) => c.position % run.variants.length === column);
  const ok = cells.filter((c) => !c.error);
  const graded = cells.filter((c) => c.passed != null);
  const sum = (pick: (c: Cell) => number | undefined) => ok.reduce((t, c) => t + (pick(c) ?? 0), 0);
  return {
    done: cells.length,
    failed: cells.length - ok.length,
    passed: graded.filter((c) => c.passed).length,
    graded: graded.length,
    latency_ms: ok.length ? sum((c) => c.latency_ms) / ok.length : null,
    tokens: sum((c) => (c.input_tokens ?? 0) + (c.output_tokens ?? 0)),
    cost_usd: sum((c) => c.cost_usd),
  };
}

/** SDKs record `gpt-4o`; the gateway's id is `openai/gpt-4o`. */
export function matchModel(recorded: string, ids: string[]): string {
  return ids.find((id) => id === recorded) ?? ids.find((id) => id.endsWith("/" + recorded)) ?? recorded;
}

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => !!v && typeof v === "object" && !Array.isArray(v);
const text = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v ?? {}));
function parse(v: unknown): unknown {
  if (typeof v !== "string") return v;
  try {
    return JSON.parse(v);
  } catch {
    return undefined;
  }
}
const ROLES: Record<string, PromptMessage["role"]> = {
  system: "system", developer: "developer", user: "user", human: "user", assistant: "assistant", ai: "assistant",
  model: "assistant", tool: "tool", function: "tool",
};

function toolCall(c: Obj): Obj {
  const fn = isObj(c.function) ? c.function : c; // OpenAI nests it, LangChain and Anthropic do not
  return {
    id: String(c.id ?? ""),
    type: "function",
    function: { name: String(fn.name ?? ""), arguments: text(fn.arguments ?? fn.args ?? fn.input) },
  };
}

/** The request a model call recorded, as a playground column. `skipped` counts content that is
 *  not text (images, files): a prompt holds text, so the page has to say they were left out. */
export function fromSpan(span: Pick<SpanOut, "input" | "model_id" | "metadata">): PromptContent & { skipped: number } {
  const md = span.metadata ?? {};
  const input = parse(span.input) ?? span.input ?? "";
  const list = Array.isArray(input) ? input : isObj(input) && Array.isArray(input.messages) ? input.messages : [input];
  const messages: PromptMessage[] = [];
  let skipped = 0;
  if (isObj(input) && typeof input.system === "string") messages.push({ role: "system", content: input.system });
  for (const raw of list) {
    if (!isObj(raw) || !(raw.role || raw.content)) {
      messages.push({ role: "user", content: text(raw) });
      continue;
    }
    const role = ROLES[String(raw.role ?? raw.type ?? "").toLowerCase()] ?? "user";
    const calls = Array.isArray(raw.tool_calls) ? raw.tool_calls.filter(isObj).map(toolCall) : [];
    const words: string[] = [];
    let results = 0;
    for (const part of Array.isArray(raw.content) ? raw.content : [raw.content ?? ""]) {
      if (typeof part === "string") words.push(part);
      else if (!isObj(part) || part.type === "thinking") continue; // never resent
      else if (part.type === "tool_use") calls.push(toolCall(part));
      else if (part.type === "tool_result") {
        const body = Array.isArray(part.content)
          ? part.content.map((b) => (isObj(b) && typeof b.text === "string" ? b.text : text(b))).join("\n")
          : text(part.content ?? "");
        messages.push({ role: "tool", tool_call_id: String(part.tool_use_id ?? ""), content: body });
        results++;
      } else if (typeof part.text === "string") words.push(part.text);
      else skipped++;
    }
    const content = words.join("\n");
    if (results && !content) continue;
    messages.push({
      role,
      content,
      ...(calls.length ? { tool_calls: calls } : {}),
      ...(raw.tool_call_id ? { tool_call_id: String(raw.tool_call_id) } : {}),
    });
  }

  const params: Obj = { ...((parse(md["llm.invocation_parameters"]) as Obj) ?? {}) };
  for (const key of ["temperature", "top_p", "max_tokens", "seed", "reasoning_effort"]) {
    const value = md["gen_ai.request." + key];
    if (value != null) params[key] = value;
  }
  const settings: PromptSettings = {};
  const number = (key: "temperature" | "top_p" | "max_tokens" | "seed", ok: (n: number) => boolean) => {
    const n = Number(params[key]);
    if (params[key] != null && params[key] !== "" && Number.isFinite(n) && ok(n)) settings[key] = n;
  };
  number("temperature", (n) => n >= 0 && n <= 2);
  number("top_p", (n) => n > 0 && n <= 1);
  number("max_tokens", (n) => Number.isInteger(n) && n >= 1 && n <= 16_000);
  number("seed", Number.isInteger);
  if (EFFORTS.includes(String(params.reasoning_effort))) settings.reasoning_effort = String(params.reasoning_effort);

  const declared = [
    isObj(input) ? input.tools : undefined,
    params.tools,
    parse(md["gen_ai.tool.definitions"]),
    parse(md["gen_ai.request.tools"]),
    Object.keys(md)
      .filter((k) => /^llm\.tools\.\d+\.tool\.json_schema$/.test(k))
      .sort((a, b) => Number(a.split(".")[2]) - Number(b.split(".")[2]))
      .map((k) => parse(md[k])),
  ].find((t): t is unknown[] => Array.isArray(t) && t.length > 0);
  const tools = (declared ?? []).filter(isObj).flatMap((t) => {
    const fn = isObj(t.function) ? t.function : t;
    if (!fn.name) return [];
    const { type: _, input_schema, ...rest } = fn;
    return [{ type: "function", function: { ...rest, ...(input_schema ? { parameters: input_schema } : {}) } }];
  });
  return { messages, model: span.model_id, settings, tools, skipped };
}

export const EFFORTS = ["none", "minimal", "low", "medium", "high"];
