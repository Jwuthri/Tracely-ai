import { appendFilters, type ExtraFilters, type TraceGrade } from "./tracesView";
import { authHeaders } from "./auth";
import type { Audit, AuditCatalog, AuditDetail, AuditRunDetail } from "./audits";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

/** A non-2xx API response. Thrown (not swallowed) so a backend outage surfaces in the route's
 *  `error.tsx` boundary instead of rendering as an empty state — the worst failure mode for an
 *  observability tool is "looks like there's no data" when the backend is actually down. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public path: string,
  ) {
    super(`Tracely API ${status} on ${path}`);
    this.name = "ApiError";
  }
}

async function apiGet(path: string): Promise<Response> {
  return fetch(`${API}${path}`, { headers: await authHeaders(), cache: "no-store" });
}

/** A signed-out response is not an application error — send the user to sign in again.
 *
 *  The middleware only checks that a session cookie EXISTS, so an EXPIRED one walks straight past
 *  it and fails here instead; sessions last 7 days, so every user hits this eventually. Left to the
 *  error boundary it renders "Something went wrong" over a stack trace, which reads as "the product
 *  is broken" rather than "your session ended".
 *
 *  403 lands here too: the active-workspace cookie can outlive your membership of that workspace
 *  (removed from it, or it was deleted), and every request then 403s with no way out from the UI.
 *  `/login` clears both cookies, which is exactly the reset that case needs.
 */
async function redirectIfSignedOut(res: Response): Promise<void> {
  if (res.status !== 401 && res.status !== 403) return;
  const { redirect } = await import("next/navigation");
  redirect("/login?expired=1");
}

/** GET + parse JSON; throws `ApiError` on any non-2xx (→ error boundary). */
export async function getJson<T>(path: string): Promise<T> {
  const res = await apiGet(path);
  await redirectIfSignedOut(res);
  if (!res.ok) throw new ApiError(res.status, path);
  return res.json() as Promise<T>;
}

/** GET a single resource by id: `404` → `null` (→ `notFound()`), other non-2xx throw. */
async function getJsonOrNull<T>(path: string): Promise<T | null> {
  const res = await apiGet(path);
  if (res.status === 404) return null;
  await redirectIfSignedOut(res);
  if (!res.ok) throw new ApiError(res.status, path);
  return res.json() as Promise<T>;
}

export type EvalScore = {
  evaluator_id?: string | null;
  evaluator_revision?: number | string | null;
  name: string;
  evaluation_level: string;
  observation_id: string | null;
  value: number | null;
  string_value?: string;
  verdict: string;
  comment: string;
  data_type: string;
  // present on streamed results (SSE run frames) for cell routing
  trace_id?: string | null;
  session_id?: string | null;
};

export type SpanOut = {
  span_id: string;
  parent_span_id: string;
  name: string;
  type: string;
  level: string;
  status_message: string;
  start_time: string;
  end_time: string | null;
  latency_ms: number | null;
  // Time to the first CONTENT token on a streamed call. For a reasoning model this is the
  // thinking/answering boundary; null when the call wasn't streamed.
  ttft_ms?: number | null;
  agent_id: string;
  agent_run_id: string;
  turn_id: string;
  step_name: string;
  model_id: string;
  tokens: number;
  cost: number;
  priced?: boolean | null;
  metadata: Record<string, string>;
  input: string | null;
  output: string | null;
};

export type Thread = {
  thread: string;
  turns: number;
  first_input: string | null;
  last_output: string | null;
  tokens: number;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  model?: string;
  cost: number;
  first_ts: string;
  last_ts: string;
  last_trace_id: string;
  grade?: TraceGrade;
  max_latency?: number;
  failing: number;
  // The conversation's agent — the registry slug its traces are filed under (the tenant, when the
  // SDK declared one). What gates, clusters, cases and scenarios are scoped by; the C-row Agent column.
  agent?: string;
  agent_id?: string;
  metadata?: Record<string, string>;
  scores?: EvalScore[]; // CONVERSATION-level metric results for the C-row columns
  // "" for a real agent run; "eval" | "sim" when the row is one of Tracely's own runs, listed
  // only while the Evals toggle is on (see TracesExplorer).
  internal_kind?: string;
  subject_id?: string; // what that run was about — the trace or conversation it graded/drove
};

// Mirrors `async_reader.SESSION_SORTS`. Sorting is server-side because the list is paginated:
// ordering only the loaded window would make "slowest first" mean "slowest of the 50 on screen".
export type SessionSort = "recent" | "started" | "duration" | "tokens";
export type SortOrder = "asc" | "desc";

export type SessionsQuery = ExtraFilters & {
  limit?: number;
  offset?: number;
  from?: string | null; // ISO-8601 (UTC) lower bound on a trace's start_time
  to?: string | null; // ISO-8601 (UTC) upper bound (exclusive)
  sort?: SessionSort;
  order?: SortOrder;
  agent?: string; // registry agent id — only that agent's conversations
  failing?: boolean; // only threads a non-advisory evaluator failed (server-side, whole set)
  multi?: boolean; // only multi-turn threads
  q?: string; // case-insensitive text over first input / last output / model / metadata / agent id
};

function sessionsParams(opts: SessionsQuery): URLSearchParams {
  const { limit = 50, offset = 0, from, to, sort, order, agent, failing, multi, q } = opts;
  const qs = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (from) qs.set("from_ts", from);
  if (to) qs.set("to_ts", to);
  if (sort) qs.set("sort", sort);
  if (order) qs.set("order", order);
  if (agent) qs.set("agent", agent);
  if (failing) qs.set("failing", "true");
  if (multi) qs.set("multi", "true");
  if (q) qs.set("q", q);
  appendFilters(qs, opts);
  return qs;
}

export async function getSessions(opts: SessionsQuery = {}): Promise<Thread[]> {
  return getJson<Thread[]>(`/api/sessions?${sessionsParams(opts).toString()}`);
}

/** How many threads match `opts` — the same filters, counted server-side. */
export async function getSessionsCount(opts: SessionsQuery = {}): Promise<number> {
  const qs = sessionsParams(opts);
  qs.delete("limit");
  qs.delete("offset");
  const r = await getJsonOrNull<{ total: number }>(`/api/sessions/count?${qs.toString()}`);
  return r?.total ?? 0;
}

export type ThreadTurn = {
  trace_id: string;
  input: string | null;
  output: string | null;
  tokens: number;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  model?: string;
  cost: number;
  latency_ms: number;
  ts: string;
  failing: number;
  scores: EvalScore[];
  verdict: string | null;
};

export async function getSession(
  id: string,
): Promise<{ thread_id: string; turns: ThreadTurn[]; scores?: EvalScore[] }> {
  return getJson(`/api/sessions/${id}`);
}

// One sequential column's chain state on a thread (see /sessions/{id}/chain-progress).
export type ChainMetric = {
  score_name: string;
  level: string;
  chained: number;
  turns: number;
  up_to_date: boolean;
  last_payload: Record<string, unknown> | null;
  updated_at: string | null;
};

export async function getChainProgress(
  id: string,
): Promise<{ thread_id: string; metrics: ChainMetric[] }> {
  return getJson(`/api/sessions/${id}/chain-progress`);
}

// ── Hierarchical trace table (conversation → message → step) ──────────────────
// A turn with its spans eagerly attached (detail mode pre-seeds the whole tree).
export type FullTurn = ThreadTurn & { spans: SpanOut[] };
// A conversation node. `turnsData` is present in detail mode and lazily filled in list mode.
export type ConvNode = Thread & { turnsData?: FullTurn[] };

export type TraceDetailData = {
  grade?: TraceGrade;
  trace_id: string;
  thread_id?: string | null; // the conversation this trace belongs to (== trace_id when single-turn)
  spans: SpanOut[];
  scores: EvalScore[];
  eval_verdict: string | null;
};

export async function getTrace(traceId: string): Promise<TraceDetailData> {
  return getJson<TraceDetailData>(`/api/traces/${encodeURIComponent(traceId)}`);
}

export type Replay = {
  verdict: string;
  candidate_trace_id: string;
  detail: Record<string, unknown>;
  created_at: string | null;
};

export type EvalCase = {
  id: string;
  agent_id: string;
  /** Agent slug — the case is gated as part of THIS agent's suite, nothing else. */
  agent: string | null;
  level: string;
  title: string;
  status: string;
  origin: string;
  source_trace_id: string;
  input_digest: string;
  match_mode: string;
  /** Source-failure evidence: the source trace fails the contract. NOT a verified fix. */
  fail_to_pass_validated: boolean;
  version?: number;
  /** Candidate-verified evidence: a specific candidate passed, at `verified_case_version`. */
  verified_candidate_trace_id?: string;
  verified_case_version?: number | null;
  verified_at?: string | null;
  verified_by?: string;
  /** Durable artifact (input + fixtures + expectations); empty = legacy, not yet snapshotted. */
  artifact_key?: string;
  artifact_digest?: string;
  assertions: Record<string, unknown>;
  reference_trajectory: { steps: { kind: string; name: string; level: string }[] };
  created_at: string | null;
  last_verdict?: string | null;
  replays?: Replay[];
  /** The most recent CI gate verdict for this case, if any. */
  last_gate?: { id: string; case_version?: number | null; status: string; verdict: string; run_id: string; created_at: string | null } | null;
};

/** A page of a growing table, plus how many rows exist in total. Lists that only ever grow
 *  (cases, gates, clusters) return this so a page can show "12–24 of 318" without loading 318. */
export type Page<T> = { items: T[]; total: number };

export const PAGE_SIZE = 25;

export function getGateCases(): Promise<Pick<EvalCase, "id" | "agent_id" | "title">[]> {
  return getJson("/api/gate/cases");
}

export async function getCases(
  limit = PAGE_SIZE,
  offset = 0,
): Promise<Page<EvalCase> & { by_agent: Record<string, number> }> {
  return getJson<Page<EvalCase> & { by_agent: Record<string, number> }>(
    `/api/cases?limit=${limit}&offset=${offset}`,
  );
}

export async function getCase(caseId: string): Promise<EvalCase | null> {
  return getJsonOrNull<EvalCase>(`/api/cases/${caseId}`);
}

/** A run with exactly this case's input — a compatible candidate (W5). */
export type CaseCandidate = {
  trace_id: string;
  env: string;
  ts: string;
  run_id: string;
  level: string;
  is_source: boolean;
  replay_verdict: string | null;
};

export async function getCaseCandidates(caseId: string): Promise<CaseCandidate[]> {
  const r = await getJsonOrNull<{ items: CaseCandidate[] }>(`/api/cases/${caseId}/candidates`);
  return r?.items ?? [];
}

export type CompareStep = { kind: string; name: string; input: unknown; output: unknown; error: boolean };
export type CaseCompare = {
  rows: { ref: CompareStep | null; cand: CompareStep | null; op: string; divergence: string | null }[];
  first_divergence: number | null;
  reference_steps: number;
  candidate_steps: number;
  structural_verdict: string;
  structural: Record<string, string[]>;
  answers: { reference: string; candidate: string };
};

export async function getCaseCompare(caseId: string, candidate: string): Promise<CaseCompare | null> {
  return getJsonOrNull<CaseCompare>(`/api/cases/${caseId}/compare?candidate=${encodeURIComponent(candidate)}`);
}

/** The case this trace was promoted into, or null — drives promote vs. remove on the trace page. */
export async function getCaseForTrace(traceId: string): Promise<EvalCase | null> {
  return getJsonOrNull<EvalCase>(`/api/traces/${encodeURIComponent(traceId)}/case`);
}

/** One user turn, plus what the agent is optionally expected to do with it. Both expectation
 *  fields default to empty: a turn with neither is graded only by the project's own evaluators,
 *  exactly as production traffic is. `tools` is checked deterministically and needs the agent's
 *  own spans on the trace; `expect` is LLM-judged and only needs the reply. */
export type ScenarioTurn = {
  message: string;
  expect: string;
  tools: string[];
};

/** A multi-turn conversation Tracely drives against the agent's own endpoint. `SCRIPTED` replays
 *  `turns` (authored, or imported from a real thread); `ADVERSARIAL` improvises toward `goal`. */
export type Scenario = {
  audit_rollout_id?: string | null;
  audit_dismissed?: boolean;
  id: string;
  agent_id: string;
  title: string;
  kind: "SCRIPTED" | "ADVERSARIAL";
  turns: ScenarioTurn[];
  goal: string;
  max_turns: number;
  // ADVERSARIAL only: OpenRouter model id the attacker uses. "" = the server's default.
  attacker_model: string;
  source_thread_id: string;
  enabled: boolean;
  created_at: string | null;
};

/** Where Tracely calls the agent. The token is write-only — the API returns `has_token`, never
 *  the value, so it can't leak into a server-rendered page. */
export type AgentEndpoint = {
  agent_id: string;
  configured: boolean;
  url?: string;
  auth_header?: string;
  auth_scheme?: string;
  has_token?: boolean;
  reply_path?: string;
  session_key?: string;
  // Dotted path to a session id the endpoint MINTS in its response. Empty = we supply the id
  // under `session_key`; set = turn 1 sends none and later turns echo what came back.
  session_path?: string;
  timeout_s?: number;
  extra_headers?: Record<string, string>;
  // Merged into every request body — tenant_id, locale, channel. Query params need no
  // equivalent: they ride along in `url`, which is posted verbatim.
  extra_body?: Record<string, unknown>;
  // Hosts `tracely simulate --endpoint-url` may target for one run. `credentials` = the saved
  // token and headers are sent there too.
  approved_hosts?: ApprovedHost[];
};

export type ApprovedHost = { host: string; credentials: boolean };

export async function getScenarios(agent?: string): Promise<Scenario[]> {
  return getJson<Scenario[]>(`/api/scenarios${agent ? `?agent=${encodeURIComponent(agent)}` : ""}`);
}

/** A workspace alert. One row = one condition + the channels it notifies. `condition.type` is
 *  either a windowed threshold (evaluated every 5 min by the worker) or an event the pipeline
 *  fires the moment it happens — see `domain/monitoring/conditions.py`. */
export type Monitor = {
  incident_open?: boolean;
  id: string;
  name: string;
  description: string;
  /** Agent slug (or id) this alert is scoped to. "" = the whole workspace. */
  target_agent: string;
  condition: {
    type: string;
    score_name?: string;
    threshold?: number;
    window_minutes?: number;
    min_samples?: number;
    /** Event conditions only: case-insensitive substring of the failure text. */
    contains?: string;
    env?: string;
  };
  channels: { type: string; url?: string; to?: string; headers?: Record<string, string> }[];
  /** The action, as a flow: ordered steps whose graph lives in `flow_layout`. Empty = the legacy
   *  channel list above still does the notifying. */
  steps?: {
    id: string;
    order_index: number;
    name: string;
    step_type: string;
    config: Record<string, unknown>;
  }[];
  /** React Flow's own `{nodes, edges}`. The API synthesises a chain when a rule has none. */
  flow_layout?: { nodes: unknown[]; edges: unknown[] } | null;
  enabled: boolean;
  min_interval_seconds: number;
  last_evaluated_at: string | null;
  last_fired_at: string | null;
  last_fired_summary: string;
  created_at: string | null;
};

export async function getMonitors(): Promise<Monitor[]> {
  return getJson<Monitor[]>(`/api/monitors`);
}

export async function getMonitor(monitorId: string): Promise<Monitor | null> {
  return getJsonOrNull<Monitor>(`/api/monitors/${encodeURIComponent(monitorId)}`);
}

export type Stats = {
  traces: number;
  spans: number;
  failing_traces: number;
  auto_failures: number;
  open_clusters: number;
  agents: number;
  cases: number;
};

export async function getStats(): Promise<Stats> {
  return getJson<Stats>(`/api/stats`);
}

/** Evaluator rows for this project (the traces table's columns). Only the fields the
 *  activation checklist reads — the editor fetches the full shape client-side. */
/** The workspace's evaluation columns. Narrow on purpose — the callers need the count, the
 *  enabled flag and (on /settings/alerts) the score name an alert can watch. */
export async function getEvaluators(): Promise<
  { id: string; enabled: boolean; name?: string; score_name?: string; level?: string }[]
> {
  return getJson<{ id: string; enabled: boolean; name?: string; score_name?: string; level?: string }[]>(
    `/api/evaluators`,
  );
}

// Per-evaluator LLM-judge cost over the last `days` — server-component shape (the browser
// equivalent lives in `lib/evaluators.ts:getEvaluatorCost` for the Columns-menu chip).
export type EvaluatorCostRow = {
  unpriced_runs?: number;
  models?: string[];
  runs: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_usd_cents: number;
  model: string;
};
export type EvaluatorCostPayload = {
  evaluators: Record<string, EvaluatorCostRow>;
  summary: {
    days: number;
    traces_in_window: number;
    total_runs: number;
    total_input_tokens: number;
    total_output_tokens: number;
    total_cost_usd_cents: number;
  };
};

export async function getEvaluatorCost(days = 30, period = ""): Promise<EvaluatorCostPayload> {
  return getJson<EvaluatorCostPayload>(`/api/evaluators/cost?days=${days}${period ? "&" + period : ""}`);
}

export type ClusterMember = {
  trace_id: string;
  is_medoid: boolean;
  summary?: string;
  input?: string;
  latency_ms?: number;
  ts?: string;
  /** earliest non-empty span status_message — for crash clusters this IS the failure */
  error?: string;
  /** the FAIL scores that put this trace in the cluster, with the judge's reason */
  failed?: { name: string; reason?: string }[];
};

// A creatable evaluator draft (built-in structural check or LLM-judge rubric) the cluster view
// opens straight in the Add Column editor — see backend evaluator_suggestion.suggest_evaluator.
export type SuggestedEvaluator = {
  name: string;
  description: string;
  kind: "structural" | "llm_judge";
  level: string;
  config: Record<string, unknown>;
  rationale: string;
};

export type FailureCluster = {
  agent_id?: string;
  agent_total?: number; // all matching occurrences for this agent, before the status filter
  id: string;
  agent: string | null;
  label: string;
  taxonomy: string;
  description?: string;
  proposed_fix?: string;
  severity?: string;
  method?: string;
  count: number;
  status: string;
  candidate_case_id: string | null;
  signature: string;
  first_seen_at: string | null;
  last_seen_at: string | null;
  members?: ClusterMember[];
  // How many traces the cluster actually has — `members` is capped by the detail endpoint so a
  // cluster that fired thousands of times doesn't ship every one of them to the browser.
  member_total?: number;
  histogram?: { t: string; count: number }[];
  suggested_evaluator?: SuggestedEvaluator;
  // Production runs vs failures per agent version, oldest first; `version: null` = runs that sent
  // no `tracely.agent.version`. `introduced_in` is set only when earlier versions ran clean.
  versions?: {
    introduced_in: string | null;
    rows: { version: string | null; runs: number; members: number; first_seen: string | null }[];
  };
};

/** `minSize` hides clusters with fewer members (>= 2); omitted = the backend default. */
export async function getClusters(
  minSize?: number,
  limit = PAGE_SIZE,
  offset = 0,
  order?: import("./clusterPriority").ClusterQuery,
): Promise<Page<FailureCluster> & { open: number }> {
  const qs = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (order) {
    qs.set("sort", order.sort);
    qs.set("direction", order.direction);
    if (order.openOnly) qs.set("open_only", "true");
  }
  if (minSize) qs.set("min_size", String(minSize));
  return getJson<Page<FailureCluster> & { open: number }>(`/api/clusters?${qs.toString()}`);
}

export async function getCluster(id: string): Promise<FailureCluster | null> {
  return getJsonOrNull<FailureCluster>(`/api/clusters/${id}`);
}

/** One graded unit in a gate run. Exactly one of `evaluation_case_id` / `scenario_id` is set —
 *  a replayed regression case, or an emulated conversation. For a scenario, `candidate_trace_id`
 *  holds the conversation (thread) id and `detail.trace_ids` the per-turn traces. */
export type GateCaseResult = {
  title: string;
  verdict: string;
  candidate_trace_id: string;
  evaluation_case_id: string | null;
  scenario_id: string | null;
  detail: Record<string, unknown>;
};

export type GateRun = {
  id: string;
  agent: string | null;
  env: string;
  git_ref: string;
  pr_number: number | null;
  status: string;
  /** Which CI execution produced the candidates (empty = paired by input digest, unverified). */
  run_id?: string;
  execution_mode?: string;
  /** The URL a simulated run tested instead of the saved endpoint ("" = the saved one). */
  endpoint_url?: string;
  /** Did the agent say it runs `git_ref`? "" = there was nothing to check. */
  revision_check?: "" | "VERIFIED" | "UNVERIFIED" | "MISMATCH";
  served_revision?: string;
  total: number;
  passed: number;
  failed: number;
  skipped: number;
  /** Cases whose required checks could not run (judge unavailable, replay did not complete). */
  incomplete?: number;
  latency_ms: number;
  total_tokens: number;
  warnings: string[];
  created_at: string | null;
  // A simulated gate is async: CI (and the UI) polls until this is set.
  finished_at?: string | null;
  cases?: GateCaseResult[];
};

export type AgentRow = { id: string; slug: string; display_name: string };

/** The project's registered agents (auto-registered on ingest). Backed by the meta-analysis
 *  selector's endpoint — same list, no reason for a second one. */
export async function getAgents(): Promise<AgentRow[]> {
  return getJson<AgentRow[]>(`/api/meta-analyses/agents`);
}

export async function getGates(limit = PAGE_SIZE, offset = 0): Promise<Page<GateRun>> {
  return getJson<Page<GateRun>>(`/api/gates?limit=${limit}&offset=${offset}`);
}

export async function getGate(gateId: string): Promise<GateRun | null> {
  return getJsonOrNull<GateRun>(`/api/gates/${gateId}`);
}

export type Trends = {
  days: number;
  daily: { date: string; traces: number; failures: number }[];
  gates_daily: { date: string; passed: number; failed: number }[];
  summary: {
    total_traces: number;
    total_failures: number;
    failure_rate: number;
    gate_runs: number;
    gate_pass_rate: number;
    cases: number;
    open_clusters: number;
    resolved_clusters: number;
    mttr_hours: number | null;
  };
};

export async function getTrends(days = 14, period = ""): Promise<Trends> {
  return getJson<Trends>(`/api/trends?days=${days}${period ? "&" + period : ""}`);
}

/** Latency / throughput / cost roll-up. Durations are milliseconds; `cost` comes from OTLP
 *  `cost_details` and is 0 for SDKs that don't report price (the panel derives it from tokens). */
export type Ops = {
  days: number;
  summary: {
    traces: number;
    p50: number;
    p95: number;
    p99: number;
    errors: number;
    error_rate: number;
    traces_per_day: number;
    tokens: number;
    cost: number;
    cost_per_1k_traces: number;
    ttft_p50: number;
    llm_calls: number;
  };
  daily: { date: string; traces: number; p50: number; p95: number; p99: number; errors: number; tokens: number; cost: number }[];
  models: {
    model: string; calls: number; p50: number; p95: number; ttft_p50: number;
    errors: number; tokens: number; input_tokens: number; output_tokens: number; cost: number;
  }[];
  slowest: { name: string; type: string; calls: number; p50: number; p95: number; max: number; errors: number }[];
};

export async function getOps(days = 14, period = ""): Promise<Ops> {
  return getJson<Ops>(`/api/ops?days=${days}${period ? "&" + period : ""}`);
}

export type SharedSession = {
  kind?: "conversation";
  thread_id: string;
  turns: FullTurn[];
  scores: EvalScore[];
};

/** A shared CI gate verdict. NOT a trimmed `GateRun` — an allow-list built server-side (see
 *  `api/routers/share.py`). There is no prompt/response text, no judge rationale, no trace or case
 *  ids, no model names, no cost, no latency, no branch name. `failed_evaluators` holds the NAMES of
 *  the checks that failed, nothing else. Don't widen this type without widening that allow-list. */
export type SharedGate = {
  kind: "gate";
  agent: string | null;
  status: string;
  total: number;
  passed: number;
  failed: number;
  skipped: number;
  pr_number: number | null;
  /** 7 chars, and only when the git ref actually looked like a commit SHA. */
  sha: string | null;
  ran_at: string | null;
  /** Whether this deployment lets a stranger sign up — picks which CTA the page shows. */
  signup_open: boolean;
  cases: { label: string; verdict: string; failed_evaluators: string[] }[];
};

/** Unix seconds; the footer tells a visitor when the link stops working. */
export type Shared = (SharedSession | SharedGate) & { expires_at?: number };

/** Read a publicly shared object. Deliberately NOT authenticated — the token in the path is the
 *  whole credential, and the visitor has no session to send. `null` on 404 (which the backend also
 *  returns for expired, revoked, and forged tokens, so a bad link and a private one look
 *  identical). */
export async function getShared(token: string): Promise<Shared | null> {
  const res = await fetch(`${API}/api/share/${encodeURIComponent(token)}`, { cache: "no-store" });
  if (res.status === 404) return null;
  if (!res.ok) throw new ApiError(res.status, "/api/share");
  return res.json() as Promise<Shared>;
}

/** Whether this workspace has its own OpenRouter key. Every LLM-backed feature (judge
 *  evaluators, clustering, meta-analysis, rolling summary, scenario gates) runs on it — there is
 *  no server-wide fallback — so the shell shows a banner when it's missing. Never throws: a key
 *  lookup failing must not take the whole app down, and "assume configured" is the quiet option. */
export async function getLlmKeyConfigured(): Promise<boolean> {
  try {
    const res = await apiGet("/api/project/llm-key");
    if (!res.ok) return true;
    return Boolean(((await res.json()) as { configured?: boolean })?.configured);
  } catch {
    return true;
  }
}

/** Hosted-cloud billing snapshot. `trace_limit: null` = uncapped (unlimited plan, or the
 *  limits don't apply). `billing_enabled: false` = self-hosted — the billing page shows its
 *  "no limits" state and the quota banner never renders. */
export type BillingUsage = {
  billing_enabled: boolean;
  plan: string;
  period: string; // "YYYY-MM" (UTC)
  traces_used: number;
  trace_limit: number | null;
  // "account" = free quota pooled across every workspace this account owns; "workspace" = this
  // project alone (paid plans, or self-host projects with no owning user).
  quota_scope: "account" | "workspace";
};

/** Never throws (same rationale as getLlmKeyConfigured): the shell's quota banner and the
 *  billing page must degrade to silence, not take the app down. Null = unknown. */
export async function getBillingUsage(): Promise<BillingUsage | null> {
  try {
    const res = await apiGet("/api/billing/usage");
    if (!res.ok) return null;
    return (await res.json()) as BillingUsage;
  } catch {
    return null;
  }
}

// ── Audits ────────────────────────────────────────────────────────────────────

export async function getAudits(): Promise<Audit[]> {
  return getJson<Audit[]>(`/api/audits`);
}

export async function getAuditCatalog(): Promise<AuditCatalog> {
  return getJson<AuditCatalog>(`/api/audits/catalog`);
}

export async function getAudit(id: string): Promise<AuditDetail | null> {
  return getJsonOrNull<AuditDetail>(`/api/audits/${encodeURIComponent(id)}`);
}

export async function getAuditRun(id: string): Promise<AuditRunDetail | null> {
  return getJsonOrNull<AuditRunDetail>(`/api/audit-runs/${encodeURIComponent(id)}`);
}
