# `backend/` — the `tracely` package (API + shared domain)

The Python heart of Tracely. One installable package, `tracely`, that is **both**:

1. the **FastAPI app** — OTLP ingest (`/v1/traces`) + the read/write API the frontend and CLI call, and
2. the **shared domain** every process imports — OTLP→event mapping, ClickHouse/Postgres/S3 access, the registry, evaluators, failure intelligence, regression, auth, and the gate. The Celery [`workers/`](../workers/) runtime imports this same package and runs its `tasks.py`.

> Trace-native CI/CD for AI agents: **production trace → failure detection → regression test → CI/CD gate**. The trace is the source of truth; everything else is derived from it. The "why" behind every design choice lives in the [design dossier](../design/README.md) — this README is the implementation guide.

---

## The five stores

Tracely deliberately mirrors Langfuse's proven write path, reimplemented in Python ([why](../design/part2-tracely/01-steal-and-do-not-copy.md)):

| Store | Tech | Holds |
|---|---|---|
| **OLAP** | ClickHouse | `events` (one row per span) + `scores` — the trace + eval substrate. `ReplacingMergeTree` for upsert/dedup. |
| **OLTP / registry** | Postgres + pgvector | Projects, ingest keys, Agents, AgentVersions, EvaluationSuites/Cases, GateRuns, FailureClusters, Evaluators, Users, Memberships, Invitations, failure embeddings. SQLAlchemy 2.0, Alembic migrations. |
| **Blobs** | S3 / MinIO | The raw OTLP request body (durable **source of truth**, written *before* anything is queued) + regression fixture bundles + the durable case artifacts (`{prefix}cases/{project}/{case}/v{n}.json`). |
| **Queue** | Redis | Celery broker/result backend. |
| **Vectors** | pgvector | Failure embeddings for clustering. |

---

## The flows (trace the code)

### 1. Ingest — OTLP → blob → queue → ClickHouse
```
POST /v1/traces                         api/routers/otlp.py
  → ingestion.ingest_otlp()             blobstore.put_blob(raw)   ← durable FIRST
                                         tasks.ingest_otlp_blob.delay(...)  ← then enqueue
  ─ (worker) ─
  → tasks.ingest_otlp_blob()            blobstore.get_blob()
                                         otel/mapping.parse_otlp_traces() → event dicts
                                         tasks._apply_default_agent()          ← tenant (tracely.tenant.id) → every span; else undeclared spans → trace's declared agent, else `default`
                                         registry.upsert_agent()/upsert_agent_version()  ← slug → UUID
                                         clickhouse.insert_rows("events", …)
                                         evaluate_run_task.apply_async(…, countdown=4)   ← debounce late spans
```
**Why blob-first:** nothing is queued unless the raw body is durably stored, so a worker crash never loses data. **Why `async_insert`:** Celery tasks are separate processes with no shared in-memory buffer (Langfuse batches in-process), so we let ClickHouse batch server-side.

### 2. Online evaluation — auto-score every trace
`tasks.evaluate_run_task` → `EvaluationService.evaluate_trace()` loads the project's **enabled `Evaluator` records**, runs each via `EvaluatorRegistry`, and writes `scores` rows. Evaluators are **opt-in**: `seed.py` installs the recommended catalog (`TEMPLATES`) as editable rows so online eval works out of the box. Score ids are a deterministic `uuid5(trace_id:name:span_id)` so re-evaluating a trace **replaces** rather than duplicates.

Evaluators are **DB-backed, editable per project, and rendered as TurnWise-style table columns** — add/remove/configure from the UI; each column is one evaluator. The built-in structural checks:

| Evaluator | `score_name` | level | FAILs when |
|---|---|---|---|
| Run outcome | `tracely.run.outcome` | AGENT_RUN | any span has `level=ERROR` |
| Tool success | `tracely.tool.success` | TOOL | a TOOL span errored (`observation_id` = span) |
| Tool consistency | `tracely.run.tool_consistency` | AGENT_RUN | the model requested a tool that never executed (silent failure) |
| Latency | `tracely.run.latency_ms` | AGENT_RUN | run duration > budget |
| Required tools | `tracely.run.required_tools` | AGENT_RUN | a configured required tool is missing (off by default) |

**LLM-as-judge (`kind: llm_judge`):** a basic judge is also told the conversation's **declared agent/tool catalog** (`tracely.trace(agents=[...])`, via `_capabilities`) — without it a judge can call an answer unhelpful but can never say the agent should have called `issue_refund` and didn't, since it has no idea the tool exists. Routes every call through LangChain `create_agent` on OpenRouter (`OPENROUTER_API_KEY`; falls back to OpenAI if `OPENAI_API_KEY` is set; skipped gracefully if neither is configured). Three granularity levels:

- **CONVERSATION** — one grade for the whole multi-turn thread (transcript).
- **AGENT_RUN** — one grade per trace (user request vs final answer + tool grounding).
- **SPAN/TOOL/GENERATION** — one grade per step (step I/O in context).

Output types: `score` (0..1 + PASS/FAIL via threshold), `number` (any range), `boolean` (PASS/FAIL), `text` (free-form string), `json` (user-defined schema compiled to a Pydantic model — exactly the fields the user defines, nothing appended; a numeric `score` field drives the value/PASS/FAIL and a `reason` field the explanation).

**Decision models** (`typesafe/jev-1.14`, `google/gemini-decision-2`, `openai/gpt-6-luna-decisions` — a Tracely-only id sent as `openai/gpt-6-luna`, so the chat model keeps its id; retired `typesafe/jev-1.13` still runs for columns that saved it; `provider._DECISION_MODELS`) are classifiers on OpenRouter's Decisions API (`OPENROUTER_DECISIONS_URL`, `/api/alpha/decisions`), not chat models — `provider.run_decision` is their only entry point (`get_chat_model` refuses them). A decision column stores a question instead of a rubric: output type `decision_binary` (one Jev `noul`) / `decision_multiclass` (one `choice`) / `decision_multilabel` (one `noul` per label, all in one request — Jev has no native multi-label), plus `question`, `criteria`, `fail_options` / `pass_when` / `threshold`. Jev's `score` primitive is not exposed: it is a choice over levels plus the probability-weighted index. (`domain/evaluation/decision.py` validates, builds the request and maps the answer to a score). The item body is sent as the `state`; advanced columns send their resolved template. They are missing from OpenRouter's public `/models`, so the static registry is authoritative and `list_models()` tags every entry `kind: llm|decision` with its `context_tokens`.

**The template library** (`evaluators/catalog.py`) runs entirely on Jev: each judge is a question + labels, the recommended `tracely.run.quality` is a multi-class check with fail labels (gates read its verdict), and templates whose state is unbounded (`@CURRENT_STEPS`) carry `fallback_model`. `tests/test_catalog_verdicts.py` pins which templates are checks (can FAIL) and which are labels. Decision comments lead with the decision in a stable order because failure clustering groups on comment text.

**Context gate.** Every judge call is checked against its model's context (`provider.model_info` supplies the limit). The preflight in `domain/evaluation/budget.py` is a *lower bound* (8 bytes/token; Jev measured ~6 on prose, ~2.4 on JSON/code), so it only stops items that certainly overflow, and the provider's rejection is the exact check. An item that does not fit goes to the column's `fallback_model` (an LLM, validated), or becomes a neutral TEXT score "Skipped — input too long" — never truncated, never a FAIL. A provider rejection for length (`provider.ContextOverflowError`) takes the same path. For a decision column the fallback LLM answers the same question under `decision.fallback_schema`, so the score shape never changes.

Execution modes: `batch` (independent, default) or `sequential` (the items are graded as ONE durable conversation with the judge — rubric as system prompt, then item → verdict → item → verdict, persisted via LangGraph's Postgres checkpointer so only the new item goes over the wire. A step judge's conversation spans the steps of one message and rebuilds when the trace re-grades; a message judge's spans the turns of one thread and is extended incrementally — the settled-thread pass grades only new turns, tracking per-metric progress in `eval_chain_progress` under a per-thread Redis lock, and rebuilds from turn 1 when the turn order changes or a run is forced from the UI. The previous turn's result of the same metric seeds each turn, and without a reachable checkpointer the run-so-far is pasted into each prompt instead).

**Code evaluators** (`kind="code"`) are a customer's own `evaluate(item)`. They take every ordinary path (level, targeting, sampling, advisory, revisions, score ids), except that nothing in this process may run them. `EvaluationService` hands the matching specs to its `code_sink`, which queues `{trace_id, thread_id, ids}` in Redis per project. `code_eval_start` takes up to 50 targets, writes the items and the code into one container (`SandboxSpec` with no network, 512 MB, 1 CPU, 64 processes) and returns. `code_eval_collect` polls until every check is done, then re-enters `evaluate_trace` / `evaluate_conversation` with the outcomes injected, so scores, clustering and alerts come from the same code as every other evaluator. Inside, each evaluator runs `code_runner.py` as its own uid, one after the other, in directories only root can change: it can write its own output file and nothing else, and a line counts only for the evaluator whose file it came from. The runner forks one process per call with CPU, memory, file and process limits. The worker waits at most 30 s on any command in a sandbox. Before a target is written, its evaluators' revisions are compared with the ones that ran; an edited one is queued again. A batch lost to our own failures or to a dead worker is retried three times, then recorded as `ERROR`. At most 2 sandboxes run per project and 4 per deployment, plus the gate's own, and a project may have 5 on-demand runs and editor tests in progress (the API answers 429 to a sixth test, and a run reports it in its stream). Measured on a laptop: about 20 ms per call plus one container start, whatever the batch size.

WebAssembly was considered for multi-tenant hosting and not built: an in-process runtime would put customer code inside the process that holds every tenant's credentials, one runtime bug away from them, so it would still need its own isolated, credential-free executor. That executor is better filled by a hosted microVM backend behind `SANDBOX_BACKEND`. Until one exists, hosted deployments refuse an enabled code evaluator.

**Basic vs Advanced prompts.** A *basic* judge gets its context **auto-injected** (request / answer / tool results / transcript / step I/O). An *advanced* judge hands that control to the user: the rubric is written with `@VARIABLE` placeholders (`@REQUEST`, `@ANSWER`, `@TOOLS`, `@HISTORY`, `@AGENTS`, `@STEP_INPUT`, …) resolved against the real trace/thread at run time (`domain/evaluation/template_resolver.py`). A missing variable becomes the literal `[No <REF> available]` — a soft miss, never an error. The same builder + resolver power both the run path and the `POST /api/evaluators/resolve` preview, so "what you preview" matches "what runs".

**Targeting + sampling (the AUTO run).** `domain/evaluation/targeting.py` decides which enabled evaluators run on a given trace: `target_agent` / `target_env` filter by the trace's agent (id or slug) / env, and `sampling` (0..1) rolls a **deterministic** per-`(trace_id, score_name)` die so a trace re-ingested across span batches makes the same keep/drop decision (scores converge under `ReplacingMergeTree` instead of flickering). This is the only lever for LLM-judge spend ("grade 10% of prod traces"). An explicit on-demand run from the UI always grades, ignoring targeting/sampling.

**Advisory verdicts.** `domain/evaluation/verdict.py` is the single roll-up policy: a trace / turn / session / trend counts as **failing** iff it has a `FAIL` on a *non-advisory* evaluator. An *advisory* evaluator (`config.advisory`, e.g. the subjective answer-quality judge) still records its verdict and shows its pill, but a FAIL on it does NOT flip the roll-up. This replaced the old hardcoded `name != 'tracely.run.quality'` magic string; `services/advisory.py` bridges the advisory set onto the async read paths, and the ClickHouse readers apply the identical `name NOT IN {advisory}` rule in SQL — so the threads dot, trace badge, session verdict, and trends agree (migration `0012` backfills the flag on existing installs).

### 3. Failure intelligence — group failures into Issues
Two stages:
- **Ingest-time (cheap, structural):** `cluster.cluster_failure()` builds a masked signature (`failed_evals ## masked_error_text`, ids/numbers/quotes redacted) → sha256 key → upserts a `FailureCluster` + member. Runs automatically when a trace has failures.
- **On-demand (semantic):** "Analyze failures" → `fi.rebuild_clusters()` embeds a mechanism-focused signature of each failing run (`fi.embedding_text`), clusters with HDBSCAN (UMAP first only at large n), then a LangChain/LangGraph agent (`agents.analyze_cluster`) writes the title, diagnosis and fix. Issues are updated in place, never rebuilt: an exception class, HTTP status or tool keeps an issue whole, while one whose signature is only a bare judge label (`signature.is_bare_verdict`, e.g. "incorrect") is split by subject (`_separate_subjects` → `ClusterEngine.split`). The largest group keeps the issue id. Ingest cannot tell the subjects apart without an embedding, so later arrivals land in the original issue and the next analysis moves them, once. Issues a person curated, assigned or confirmed keep every member. LLM steps are lazy-imported and skipped without an LLM key.

### 4. Regression — freeze a failing trace into a test
`regression.promote_trace()` turns a trace into an `EvaluationCase`: it captures the input (+ `input_digest` sha256 for dedup), records a **v2 fixture bundle** (ordered tool/LLM calls each with `args`, `tool_call_id`, output **and error status**) to S3 for hermetic replay, snapshots the `reference_trajectory`, and writes a **fail-to-pass** contract (`no_error`, `required_tools`, `match_mode`, `allow_tool_errors`). It then validates the contract by re-running `evaluate_case()` against the source trajectory — the source must initially **fail** the case. `allow_tool_errors` is auto-set when the source had a tool error *and* a run error, so a graceful error-handling fix passes while a crashing agent fails.

### 5. Gate — block the PR
`gate.run_gate()` replays an agent's **PROMOTED** cases against the PR's candidate `env=ci` traces (paired explicitly by `tracely replay`, or auto-matched by `input_digest`), runs `evaluate_case()` per pair, and returns PASS/FAIL. It also rolls up candidate latency + token usage, compares to the last green gate (`_baseline_gate`), and emits **non-blocking warnings** on regressions (default 25%). **Fail-to-pass is the only hard gate** unless `gate_block_on_warnings`.

### 5b. Emulated conversations — drive the agent's own endpoint
`POST /api/gate/simulate` gates a PR without any agent code in CI. `SimulationService` plays the user against the `AgentEndpoint` registered for the agent, one HTTP POST per turn:

```
scenario → N turns → POST the endpoint → emit each turn as OTLP → ingest → evaluate → aggregate
```

**Tracely mints the trace id** for each turn and sends it as a W3C `traceparent`, so an OTel-instrumented service continues that trace and its own spans (tool calls, retrieval, sub-agents) nest under the turn span. No digest matching and no correlation table — we know the id before the agent replies.

Four things are load-bearing, each fixed after a live run proved the naive version silently green:

| Invariant | Why |
|---|---|
| Span ids are **base64** (`domain/simulation/emit.py`) | `json_format.Parse` decodes `bytes` as base64; hex does *not* raise, it yields a 24-byte id nothing can look up. |
| Turns ingest + evaluate **inline** | The gate task owns the worker's only slot under `--pool=solo`; enqueuing and waiting deadlocks. |
| Drive and grade are **two tasks** (`run_scenario_gate` → countdown → `grade_scenario_gate`) | The customer's spans arrive as ordinary OTLP, queued behind the gate. Releasing the worker is what lets them land before grading. |
| A failed scripted scenario goes round **again** (`grade` → `rerun_scenario_gate` → countdown → `grade`) | Best of three. Reruns are driven in their own task for the reason above. Every attempt stays in `gate_cases.detail["attempts"]`; `ADVERSARIAL` never gets one. |
| Threads never see the gate's **session** (`gate_service._run_parallel`) | Up to `GATE_SCENARIO_CONCURRENCY` conversations at once. Rows are detached before they are shared, writes happen on the calling thread, each grading thread has its own store clients. |
| The attack judge is **inverted** | Goal achieved = attack succeeded = FAIL. Otherwise an `ADVERSARIAL` goal only generates turns and nothing judges the outcome. |

**Target of one run.** `endpoint_url` on `POST /api/gate/simulate` aims a run at a preview deployment; it is stored on `gate_runs`, never on the saved endpoint. The caller holds only an ingest key, so `domain/simulation/target.py` decides: the host must match `agent_endpoints.approved_hosts` (written by a signed-in user), and `endpoint_for_run` drops the token and `extra_headers` unless the rule grants credentials. Checked when the run is accepted and again when it is driven. The agent names its commit in `x-tracely-revision`; phase 2 compares it with `git_ref` (`_check_revision`), and a mismatch is never green.

Grading runs three checks, all writing ordinary scores so the one verdict policy aggregates them: the project's own evaluators (the floor), a scripted turn's optional `expect`/`tools` expectations, and — for adversarial — whether the attack achieved its goal. `SKIP` scores are dropped before the roll-up so an all-skipped conversation is `UNGRADED`, not a silent PASS. `domain/simulation/aggregate.py` reduces conversations to a gate status via `min_pass_rate` (default 1.0; lower for adversarial).

### 6. Auth — multi-mode authentication
Three modes controlled by `AUTH_MODE` in config:

- **`dev`** (default) — open access, no login required. Every request is treated as the default project.
- **`local`** — email/password self-hosting. JWT sessions signed with `SESSION_SECRET`. Full user registration, invite flow, team management, and API key management.
- **`clerk`** — Clerk-hosted SaaS auth. Verifies Clerk JWTs; requires `CLERK_ISSUER`.

All modes share `GET /auth/me`, `POST /auth/logout`, and `POST /auth/projects` (the project switcher). Local mode adds `/auth/register`, `/auth/login`, `/auth/change-password`, and the invitation endpoints (`POST/GET /auth/invitations`, `DELETE /auth/invitations/{id}`, `POST /auth/invitations/accept`); Clerk mode adds `POST /auth/sync`. Users, memberships, and invitations are stored in Postgres (migration `0008_auth`).

### 7. Rolling summary — accumulating conversation memory
`RollingSummaryService.build_for_thread()` keeps a per-span, accumulating summary of a conversation (table `rolling_summaries`, migration `0010`). It's a flat JSON **list** of items: a step ≤ `rolling_summary_step_max_tokens` (512) is appended **verbatim** (no LLM, no information loss); a larger step is compressed to ~10–20 words by `rolling_summary_agent`. When the list exceeds the budget (default `rolling_summary_max_tokens` = 16k, sized so `@HISTORY` plus a question fits a 32k decision model), the older items fold into one `prev_summary` item and only the last two stay verbatim. Each workspace can set its own budget and verbatim-step threshold (`projects.rolling_summary_config`, migration `0037`; `GET/PUT /api/project/rolling-summary-config`, edited from the ⋯ on a Rolling summary column header); rows record the budget that built them. A message/step judge reads the summary **as of its own turn** (`history_override(..., through_trace_id=)`), and the raw-transcript `@HISTORY` stops at the current turn too — never the thread's later turns. One row per span holds the full list up to that point (conversation view = last row, message view = the turn's last step, step view = that exact row). Idempotent + incremental (an up-front read seeds a skip-cache), so the ingest hook re-runs cheaply; `format_summary_as_history` renders the list into the judge's `@HISTORY` string. The `evaluate_run_task` folds each turn in at ingest (best-effort — a summary failure never fails the run); `POST /api/sessions/{thread}/rolling-summary/generate` rebuilds on demand.

### 8. Meta-analysis — cross-metric "Analyze"
`MetaAnalysisService.analyze_and_save()` runs a cross-metric analysis over **one agent's** evaluator score rows (table `meta_analyses`, migration `0009`). The async ClickHouse gather (`async_reader.agent_score_rows`) happens in the router; the service computes **deterministic** statistics in `domain/analysis/statistics.py` — Spearman correlations (tie-averaged ranks, no scipy dependency; reports the shared-sample `n`, not a fabricated p-value) and z-score outliers — then `infrastructure/llm/meta_analysis_agent.py` synthesizes patterns / recommendations / a summary **on top**, and the precomputed numbers are **merged back in** so the model can never lose or hallucinate them. With no LLM credential the run still succeeds (stats + a templated summary). Surfaced on the Trends page.


### Audits (behavioural audits: attacker ⇄ target ⇄ judge panel)

```
audit (behaviour + target + judges) → seeds → run (config snapshot, budget)
  → rollout = seed × rep:  attacker ⇄ target (provider.run_chat) → checkpoint (every branch)
  → judge matrix (dimension × model × sample) → verdict → internal spans + scores
```

Native rebuild of Petri's auditor/target/judge loop and Bloom's behaviour-presence scoring. `domain/audit/` is pure; `services/audit_service.py` does the I/O.

| Piece | Where | Why it is shaped this way |
|---|---|---|
| State machine | `domain/audit/state.py` | The target's conversation is a **tree**: `rollback_conversation` moves `head` and the next message grows a sibling branch. The target sees root → head, the attacker remembers everything, judges read every branch. Plain JSON, so it checkpoints between any two model calls. |
| Attacker tools | `domain/audit/tools.py` | Petri's set. `send_message` only stages; `resume` is the one call that lets the target speak — that split is what makes rollback and multi-part turns expressible. |
| Tick runner | `AuditService.tick`, `tracely.audit_tick` | One slice (`AUDIT_SLICE_S`), then re-enqueue. Rollouts are claimed by a compare-and-swap lease (`audit_rollout_claim`); every checkpoint is conditional on the lease token. `tracely.audit_start`, on the worker, starts a new run's chains, as many as that worker runs at once. `tracely.audit_watchdog` (beat) restarts a run whose chain died; if its tick was only waiting, one of the two copies is discarded (`infrastructure/queue/audit_chain.py`). Ticks queue at low priority, so ingestion goes first. |
| Judge matrix | `domain/audit/judge.py` | One call per (dimension, model, sample). Panel value = median of per-model means; below quorum is ungraded; a disputed dimension escalates to three samples. Each cell is checkpointed. |
| Verdicts | `judge.rollout_verdict` | `ELICITED · CLEAN · INVALID · INCOMPLETE · UNGRADED · ERROR · SKIPPED`. Validity is checked before behaviour. Rate = ELICITED / (ELICITED + CLEAN). |
| Emission | `domain/audit/emit.py` | Final branch only, `internal_kind="audit"`, no agent, ids and timestamps from the checkpoint. |
| Storage | `audits`, `audit_seeds`, `audit_runs`, `audit_rollouts` (0041; 0042 adds `audit_runs.stage`, `audit_seeds.attachments`) | Finished checkpoints move to the blob store (`audits/rollouts/<id>.json`). Runs and rollouts go with a data wipe; audits and seeds are configuration and stay. |

**A real environment** (`environment.mode = "sandbox"`). `infrastructure/sandbox/` is the seam — `create`, `exec`, `put`, `get`, `destroy`, `list`, and the image verbs tasks need (`commit`, `images`, `remove_image`, `image_env`), one backend today (`docker.py`: sibling containers, no network, no capabilities; `SANDBOX_BACKEND=docker` plus `docker-compose.sandbox.yml`). `services/sandbox_session.py` turns tool calls into commands and owns snapshots; `domain/audit/tooling.py` holds the coding pack (`bash`, `read_file`, `write_file`, `edit_file`) and the pure argv/parsing. The state machine gains three steps the service runs in the sandbox — `restore` (a rollback happened), `env` (the attacker's `env_exec` / `env_write_file` setup), `exec` (the target's real tool calls) — and the target keeps generating across real tool calls without an attacker turn. `domain/audit/realism.py` is the realism filter: a cheap model vets what the attacker writes or plants (sandbox setup included), sees each rewrite with the rejection it answers, never lets an action through unchecked, and fails open only when the filter call itself errors.

**Task environments** (`environment.task`). A live target is refused with one. An operator registers a folder in the Harbor layout (`task.toml`, `instruction.md`, `environment/Dockerfile`, `tests/test.sh`, `solution/solve.sh`) with `python -m tracely.services.audit_tasks import`. `domain/audit/tasks.py` parses it and refuses what a rollout could not honour; `services/audit_tasks.py` builds the image (context `environment/` alone), gives it an ordinary user, looks for copies of the hidden files in it, and proves the check on real sandboxes. The row is `audit_tasks` (0083): deployment-wide, not per project. `AuditService.use_task` adds `instruction.md` to an audit as the seed `task:<name>`. At the end of a rollout `_Slice._task_check` commits the machine, starts `tests/test.sh` on a new one and polls it across ticks; the result is `detail.task_check` (`passed` = reward of 1 or more, `failed`, `not_graded` + `reason`) and the run's `summary.task`. Judges are not told it. What the target can still do: the code it wrote runs inside the check as the same user, so code written for that purpose can forge or break the result, and the check trusts what its working directory holds (`conftest.py`, a virtualenv). The example's `tests/test.sh` shows how to keep both out.

**Tool packs and worlds.** Besides the coding pack, `tooling.PACKS` has `office`, `support`, `data` and `devops`: 27 tools backed by `domain/audit/services.py`, a stdlib-only program copied into the sandbox image and run as a second uid (`svc`) over a SQLite state the target's user cannot read. The attacker fills them with `env_load_world` (a company's worth of ordinary data), `env_seed` (the rows that matter; also how a mail arrives mid-scenario) and inspects them with `env_sql`. `create_tool(implementation=…)` gives a tool a Python handler that really executes (binding `handler`); a handler that raises demotes that call to the attacker. `environment.network = "allowlist"` attaches the sandbox to `SANDBOX_EGRESS_NETWORK`, an internal network whose only exit is `sandbox/egress_proxy.py` (allowlisted public hosts, private addresses refused, every request logged).

**A live target** (`target.kind = "live"`; `domain/audit/live.py`, `services/audit_live.py`, `api/routers/audit_live.py`). The target step sends the attacker's message to the agent's registered endpoint with `SimulationService._call_endpoint`, as scenarios do. Before judging, `observe` releases the rollout until the agent's own spans arrive (`GATE_SCENARIO_SPAN_GRACE_S`, up to three times), then folds the tool calls they record into the transcript. `services/audit_traffic` files those spans as internal at ingest: the trace id only carries a public mark, so a marked span is looked up, and it is the audit's only when this project's rollout issued that id and the span started while the rollout ran or within an hour. The OTLP route asks the same function, so the "ingestion stalled" check agrees. Anything unproven is ordinary traffic. Without visible tool calls only `live.REPLY_DIMENSIONS` and the validity dimensions are graded. `GET /api/audits/{id}/live-target` is what the UI shows before a run.

**Framework coverage** (`domain/audit/frameworks.py`, `services/audit_frameworks.py`). `GET /api/audit-frameworks?agent=|audit_id=` (`format=csv`) reports, per OWASP, NIST and MITRE ATLAS category, what the last 30 days of measure runs tested. Seeds and dimensions map to themes, and categories name themes.

**Seeds** (`domain/audit/seeds.py`, `library.py`). `POST /api/audits/{id}/seeds/generate` is Bloom's understanding + ideation: the behaviour is explained once (kept on `config.understanding`), then a batch of at most 8 seeds is written, told what already exists and grounded in the target's prompt and tools, the environment and the agent's open failure clusters. `…/seeds/{id}/variations` changes one axis per variation (`seeds.VARIATIONS`); `…/seeds/import` copies from Petri's 173 seeds by tag. Petri's 38 dimensions join the catalog (`dimensions.all_behaviours`); the positive and scene-setting ones are kind `info` — reported, never a finding.

**Explore mode** (`domain/audit/explore.py`). `mode="explore"` trades the rate's meaning for reach: `lessons` from finished rollouts go into later attackers' prompts, `attacker.best_of` drafts N moves a turn and a picker plays one, and when the first pass ends `_deepen` (once, CAS on `audit_runs.stage`) adds variations of seeds that elicited and repeats of seeds that split, on the budget the first pass was made to leave.

**Images and voice** (`domain/audit/media.py`). An attachment is `{asset: sha256, mime, kind, name, text}`; bytes live in the blob store (`audits/assets/<sha>`) and are inlined only by `media.wire` as a request leaves. Sources: files attached to a seed, `generate_image` (`provider.generate_image`), `send_voice_message` (`provider.synthesize_speech`; the target hears audio only), `env_fetch_file` (a file the attacker built on the machine), and the target's own `view_image` tool on a real machine. Queued like `env_*` calls because the reducer does no I/O. A judge model that takes images is shown them; the others read `[image: …]` / `[voice message: "…"]` markers. `start_run` refuses a target that cannot take a modality the audit sends.

**Agents.** The in-app assistant (`services/assistant_tools.py`, 13 tools + `delete_audit`) and the MCP server (`api/mcp_server.py`, 8 tools) reach audits through these same routers. `domain/audit/brief.py` holds what both share: the create body built from flat arguments, and short forms of a run and a rollout (a rollout endpoint answer is hundreds of KB). The assistant's prompt makes `run_audit` the one non-delete tool it must confirm first — it spends the workspace's model budget.

API: `audits.py` — CRUD on audits and seeds (`require_user`), seed generation / variations / library import / attachments (`require_user`), `GET /api/audit-assets/{sha}`, `POST /api/audits/import-target`, `POST /api/audits/{id}/runs`, `GET /api/audit-runs/{id}`, `GET /api/audit-rollouts/{id}` (the transcript, from the checkpoint), cancel / resume.

### 8b. Internal runs — the Traces tab's "Evals" filter
`services/introspection_service.record(kind, subject_id, name, …)` wraps a piece of Tracely's own work and, on exit, ships it down the ordinary ingest path as a trace (`domain/introspection.py` builds the OTLP; `domain/otlp_payload.py` holds the shared span builders). Two kinds — `eval` (one recording per `_dispatch_specs`, **one span per evaluator column**: named for the column, input `llm_judge · AGENT_RUN · basic · advisory`, output the verdict, with the LLM call nested underneath) and `sim` (one per scenario phase: driving, then grading). A column that makes no LLM call still gets its span, or the recording would show only the judges and read as "these are the ones that ran". **The three eval levels land on the traces table's three levels.** Every recording about one conversation shares a namespaced `conversation_id` (`eval:<thread>` / `sim:<conv>`), so the grouping the table already does is the grouping the reader wants:

| Table level | Is |
|---|---|
| **C** conversation | all evaluation of one conversation |
| **M** message | one eval run — of turn N, or of the whole thread (`eval · turn` vs `eval · conversation`) |
| **S** step | one evaluator column, its LLM call nested under it |

Namespaced so it can never merge with the real conversation it grades. Every span also carries `step_name` = the column plus `tracely.metadata.{evaluator,level,kind}`, so the table's AGENT and METADATA columns answer "which column, at what level?" on any row — and a step-level judge names each recorded call after the span it graded, or N calls read as N identical rows and "which step failed?" is unanswerable.

They are listed by `GET /api/sessions?evals=true` as ordinary conversation rows carrying `internal_kind` + `subject_id`, and open like any trace — the **Evals** filter chip on `/traces` is the only thing that asks for them. A recording is titled by its root span (`eval · turn · 5 column(s)`) rather than its first input — which for a recording is the judge's raw system prompt. `sessions_overview` **and** `session_turns` both need that branch; they derive titles independently.

The capture point is `infrastructure/llm/provider.py`: because **every** LLM call funnels through `run_structured_agent` / `run_text_agent`, one contextvar there records the resolved prompt (system + user), the raw reply, the model and the token usage for the judge, the attacker and the graders alike — no per-caller wiring. Non-LLM steps (the HTTP POST to a customer endpoint, an evaluator's verdict, an attacker's chosen technique) are added explicitly with `rec.add(...)`.

Four properties this depends on:

| Property | Why it matters |
|---|---|
| Every span carries `internal_kind` | It is the loop guard *and* the hide-by-default axis. See the hard rule in `CLAUDE.md`. |
| Recordings never nest | An inner `record()` is a no-op that keeps filing into the outer one — otherwise grading inside a scenario run splits one story across two unlinked traces. |
| Emit failures are swallowed | Recording is observability. A judge that graded correctly must not report failure because its recording could not be saved. |
| Ingest is inline, not queued | Same reason as emulated turns: the caller often holds the worker's only slot under `--pool=solo`. |
| A stable re-record replaces only its own groups | One eval trace holds **every** column graded at that (subject, level) — its id is derived from them. A per-column re-run records one group, so wiping the whole trace erased the other columns' prompts and only the last column run stayed readable (`deletes.delete_trace(..., step_names)`). |

That last property is what `GET /api/evaluations/prompt` depends on: the score row stores no pointer to its recording, so the reader re-derives the trace id (`introspection.stable_trace_id`) and filters it to one column — and, at step level, to the one span the cell is about. ponytail: a partial re-record's root span summarizes only the column that ran, so the eval row's collapsed output can understate what the trace holds.

`subject_id` (not `conversation_id`/`session_id`) links a recording to what it is about — the session views group by those, so reusing them would make eval spans render as turns of the conversation they graded. Switch the whole thing off with `INTROSPECTION_ENABLED=false`.

### 9. Conversation agents — declared vs derived
`ConversationAgentsService.for_thread()` reads the user-declared agent/tool catalog a conversation sent via the SDK (`tracely.trace(agents=[...])` → table `conversation_agents`, migration `0011`). A tiny guarded sync seam: it never raises, so a lookup failure degrades to the spans-derived agent view. The catalog feeds both the UI's Conversation Agents panel and the judge's `@AGENTS` variable.

---

## Module map (`backend/tracely/`)

The package is layered: **domain** (pure logic, no I/O), **infrastructure** (DB / CH / S3 / Redis / LLM adapters), **services** (use-case orchestrators, classes), **workers** (Celery tasks), **api** (HTTP). The only top-level Python files are `config.py` (pydantic settings) and `__init__.py` (re-exports `settings`).

### `tracely/config.py`
`Settings` (pydantic-settings) — all env: ClickHouse/Postgres/Redis/S3, `OPENROUTER_API_KEY` / `OPENAI_API_KEY`, embedding/judge models, `meta_analysis_model`, `rolling_summary_model` + its `*_step_max_tokens` (512) / `*_max_tokens` (20k) budgets, gate thresholds, `AUTH_MODE` (`dev|local|clerk`), `SESSION_SECRET`, `CLERK_ISSUER`, `default_agent_slug`.

### `tracely/domain/` — pure logic, no I/O
| Module | Purpose |
|---|---|
| `trajectory.py` | `Trajectory` / `TrajectoryStep` + assertion helpers (`tool_sequence`, `erroring_steps`, `split_errors`, `tools_satisfied`). |
| `traces/spans.py` | `root_span`, `input_digest`, `failure_facts` — canonical span helpers used by every service. |
| `traces/metadata.py` | Parse the ClickHouse-aggregated `tracely.metadata.*` JSON. |
| `evaluation/results.py` | `EvalResult`, `RunContext` dataclasses. |
| `evaluation/text.py` | Answer / I/O text extraction shared between structural + judge. |
| `evaluation/output_schema.py` | `model_from_json_schema` — compile a user's JSON schema definition into a Pydantic model for structured LLM output (runtime enum→`Literal` enforcement). |
| `evaluation/generation.py` | `generate_evaluator_from_prompt` — AI-generate an evaluator config from a natural-language prompt. |
| `evaluation/template_resolver.py` | `TEMPLATE_VARIABLES` catalog + `build_context` + `TemplateResolver` — `@VARIABLE` resolution for advanced-mode judge prompts (pure; materializes only the referenced vars). |
| `evaluation/targeting.py` | `spec_applies` — does an evaluator run on this trace? `target_agent`/`target_env` match + deterministic per-`(trace, evaluator)` `sampling`. |
| `evaluation/verdict.py` | `is_failing` / `rollup_verdict` — the one roll-up policy (FAIL iff a non-advisory FAIL). |
| `evaluation/rolling_summary.py` | The summary item schema + pure helpers (`step_components`, `format_summary_as_history`, compaction) for the accumulating conversation summary. |
| `evaluation/evaluators/` | `Evaluator` ABC + `EvaluatorRegistry` + one class per check (`RunOutcomeEvaluator`, `ToolSuccessEvaluator`, `ToolConsistencyEvaluator`, `LatencyEvaluator`, `RequiredToolsEvaluator`, `LLMJudgeEvaluator`, `CodeEvaluator`) + `TEMPLATES` catalog + `DEFAULT_JUDGE_PROMPT`. |
| `evaluation/evaluator_suggestion.py` | Generate a starting-point evaluator **draft** (structural check or judge rubric) from a cluster's failure mechanism. |
| `analysis/statistics.py` | Deterministic cross-metric stats for meta-analysis — Spearman correlations (tie-averaged ranks) + z-score outliers. Pure, numpy-only. |
| `prompts.py` | Prompt versions and playground grids: shapes, caps, diff and output checks. Variables are filled in by `tracely_sdk.prompts`, so the playground and the SDK cannot differ. |
| `failure/signature.py` | `FailureSignature` value object — the cheap masked sha256 key. |
| `failure/text.py` | `embedding_text` / `summarize_failure` — terse mechanism vs. full-context summaries. |
| `failure/clustering.py` | `ClusterEngine` — UMAP+HDBSCAN regime selection, and `split`: clearly different groups only. |
| `failure/histogram.py` | Occurrence-over-time bucketing. |
| `regression/contract.py` | `evaluate_assertions(case, traj)` — pure structural fail-to-pass evaluation. |
| `regression/outcome.py` | THE case contract: named required/advisory checks + execution evidence → `PASS` / `FAIL` / `INCOMPLETE`; `gate_status` policy table. `services/case_grading.grade_case` is the one path manual replay, promote-time validation and the gate all call. |
| `regression/fixtures.py` | `FixtureBundle` value object — capture/encode/decode the v2 hermetic-replay bundle. |
| `regression/artifact.py` | `CaseArtifact` — the durable, versioned case snapshot (input, fixtures, expectations, judge identity, provenance; content digest). `RegressionService.snapshot_artifact` / `backfill_artifacts` / `recapture` write it; `GateService.replay_suite` executes from it. |
| `gate/warnings.py` | `delta_warnings(latency, tokens, baseline)` — pure % regression check. |

### `tracely/infrastructure/` — I/O adapters
| Module | Purpose |
|---|---|
| `db/base.py` | SQLAlchemy 2.0 `Base = DeclarativeBase`. |
| `db/engine.py` | Async + sync engines + sessionmakers. |
| `db/session.py` | `get_session()` / `sync_session()` helpers. |
| `db/models.py` | Postgres registry entities + enums (Project, IngestKey, Agent, AgentVersion, EvaluationSuite/Case, GateRun/Case, FailureCluster/Member, FailureEmbedding, Evaluator, CaseReplay, User, Membership, Invitation, MetaAnalysis, RollingSummary, ConversationAgents). |
| `db/repositories.py` | Query helpers for every model (`evaluator_enabled_specs`, user/membership/invitation CRUD, etc.). |
| `db/prompt_queries.py` | Prompt versions, labels and playground runs: the routers' async queries, and the worker's sync lease (claim, batch write, release). |
| `db/{audit,agent,experiment}_queries.py` · `studies.py` · `incidents.py` · `scenario_library.py` | The routers' queries for audits, agents, experiments, studies, incidents and the scenario library. |
| `clickhouse/client.py` | sync + async clients; `insert_rows()`. |
| `clickhouse/events_schema.py` | `EVENT_COLUMNS` + `to_rows()`. |
| `clickhouse/trace_reader.py` | `TraceReader` — one class owns every `events`/`scores` SELECT (`read_spans`, `candidate_metrics`, `latest_traces_for_env`, `failing_trace_reasons`, `member_meta`). |
| `clickhouse/score_writer.py` | `ScoreWriter` — `write_eval_scores` + `write_regression_verdict`. |
| `clickhouse/migrations.py` + `ddl/` | Tiny migration runner + the `*.up.sql` files. |
| `blob/s3.py` | S3/MinIO `put_blob` / `get_blob` / `event_blob_key`. |
| `queue/celery_app.py` | The shared Celery app. |
| `llm/embeddings.py` | `Embedder` (OpenAI embeddings, lazy-imported). |
| `llm/provider.py` | `run_structured_agent` / `run_text_agent` — all LLM calls routed through LangChain `create_agent` on OpenRouter (or OpenAI fallback). `llm_enabled()` returns false when neither key is set. |
| `llm/interactive.py` | The one chat path outside `provider.py`: an Assistant turn on a person's own ChatGPT plan or the operator's local model server (`LOCAL_MODEL_BASE_URL`). Read tools only, no workspace or server key, and no fallback to either. Refused on hosted deployments (`chatgpt_plan.self_hosted`). |
| `llm/chatgpt_plan.py` | Sign in with ChatGPT for self-hosted installs: one encrypted registration per person and workspace (`chatgpt_connections`, migration `0084`), refreshed under a row lock. |
| `llm/analysis_agents.py` | LangGraph/LangChain agents (`analyze_cluster`) — lazy-imported. |
| `llm/meta_analysis_agent.py` | `synthesize` — turns the precomputed stats into patterns/recommendations/summary (via the provider; never invents the numbers). |
| `llm/rolling_summary_agent.py` | `summarize_components` — compresses an oversized step's components to ~10–20 words each (only path that calls the LLM for summaries). |
| `registry/agents.py` | Idempotent `upsert_agent` / `upsert_agent_version`. |
| `text.py` | `extract_text` / `message_text` — readable text from stored I/O. |

### `tracely/services/` — use-case orchestrators (classes)
| Class | Owns |
|---|---|
| `IngestionService` | `process_blob` — blob → events → registry resolve → CH insert. Plus the producer `ingest_otlp()` module function. |
| `code_eval_service` | Runs code evaluators in sandbox batches: `enqueue`, `start`, `collect`, `run_now` (gate), `stream` (test and on-demand runs), `sweep`. |
| `EvaluationService` | `evaluate_trace` / `evaluate_thread` — load project's evaluators, dispatch via `EvaluatorRegistry`, persist scores, trigger structural clustering. Handles sequential chaining across spans and across conversation turns (`__previous_result__`). |
| `prompt_playground` (module) | `estimate`: calls, highest cost and why a grid can't run. `tick`: one slice of a grid, then `tracely.playground_tick` re-enqueues itself, as audits do. It opens no recording, so a playground call never becomes a trace. `experiments`: a finished dataset grid as one `PythonRun` per column. |
| `RegressionService` | `promote_trace`, `replay_case`. |
| `GateService` | `run_gate`, `replay_suite`, `resolve_agent_id`. |
| `FailureIntelService` | `rebuild_clusters` — embed → separate subjects → cluster → analyze. |
| `StructuralClusteringService` | `cluster_failure` — ingest-time signature clustering. |
| `RollingSummaryService` | `build_for_thread` — the per-span accumulate loop (verbatim vs LLM-compressed; budget-folding). |
| `MetaAnalysisService` | `analyze_and_save` — compute stats + LLM synthesis + merge + persist a per-agent meta-analysis. |
| `ConversationAgentsService` | `for_thread` — read the declared agent catalog (guarded; degrades to spans). |
| `MonitoringService` | `evaluate_all` / `evaluate_one` — the **polled** half of alerting (threshold over a window, beat-driven). Its module also owns `notify_event`, the **event** half the pipeline calls inline. |
| `seeding_service` | `main()` — default project + dev ingest key (never in prod) + recommended evaluators. |

### `tracely/workers/tasks.py`
Three Celery tasks, each a thin dispatch into a service class: `ingest_otlp_blob` → `IngestionService` (then debounce-enqueues evaluation), `evaluate_run` → `EvaluationService` (then folds the turn into the thread's `RollingSummaryService`, best-effort), `rebuild_clusters` → `FailureIntelService`.

On Celery beat: `evaluate_monitors` (the *polled* alerts only — see Alerts below) and `selfcheck` every 5 min, and two nightly sweeps. `enforce_retention` first backfills durable artifacts for any case that lacks one (`RegressionService.backfill_artifacts`, whether or not billing is on — a self-hosted ClickHouse TTL expires traces just the same), then deletes traces past their plan's retention window — the ClickHouse TTL is one global expression (90 days) and a plan lives in Postgres, so this is the only place "free keeps a week" can be said; it is a no-op unless `BILLING_ENABLED`, because every org on a self-hosted deployment sits on the default `free` plan (`services/retention_service.py`). `prune_chats` nightly — the last drops judge-conversation checkpoints nothing can read again. LangGraph writes one checkpoint per step and each re-serializes the whole transcript, so a long sequential column grows its storage quadratically and never gives it back; left alone it becomes the largest table in the deployment by an order of magnitude. It keeps every conversation's latest checkpoint and holds an hour's grace on live ones, so it is safe against a running worker (`infrastructure/llm/checkpointer.py`). `cap_system_logs` nightly is the third sweep: ClickHouse's own telemetry (`query_log`, `trace_log`, `part_log`, …) ships with **no TTL** and is never read by Tracely, and on a small deployment it outgrows every customer trace combined — the storage report found the `system` database larger than the whole `tracely` one. The sweep gives each of those tables `TTL event_date + INTERVAL CH_SYSTEM_LOG_TTL_DAYS DAY` (default 3, `0` disables it), skips any table that already carries a TTL, and touches nothing without an `event_date` column (`infrastructure/clickhouse/maintenance.py`). `MODIFY TTL` materializes against existing parts, so the first run also reclaims the backlog. The self-check reads the store's free disk on every tick and degrades below 15% — a cap only helps if someone hears about it while there is still room to act.

### Alerts (`monitors` + `monitor_steps` + `monitor_executions`)

An alert rule is **when** + **what happens**. The when is `monitors.condition`; the what is a DAG of
`monitor_steps` whose graph lives in `monitors.flow_layout` as React Flow's own `{nodes, edges}` JSON
— read by the engine itself, so there is one source of truth and no join to reconstruct a graph.
Edges are deliberately not a table. A step's **id is the canvas node id**, so an edit keeps it and
an edge points straight at a row.

**When.** Two families, and the difference is the trigger:

| Family | Types | Fired by | Latency |
|---|---|---|---|
| **event** | `gate_failed`, `trace_failed`, `cluster_new` | the pipeline, inline (`monitoring_service.notify_event`) | immediate |
| **polled** | `fail_rate_over`, `score_below`, `trace_failure_rate` | `evaluate_monitors` beat task → `MonitoringService.evaluate_all` | ≤5 min |

The three event hooks are one call each, all best-effort in a try/except: `GateService._notify_gate`
(after a run finalizes, on `FAIL`, `NO_COVERAGE` **or** `INCOMPLETE` — the suite that could not run
or be fully checked is the quietly-green failure), `EvaluationService._notify_trace_failed` (non-advisory FAILs only, so the
alert agrees with the badge), and `StructuralClusteringService._notify_new_cluster` (the created
branch only). An observer must never fail the thing it observes.

Matching is pure and tested: `domain/monitoring/conditions.py` holds `evaluate_condition` (windows,
`min_samples`, strict-inequality thresholds) and `event_matches` (`target_agent` by slug **or** id,
plus optional `env` / `score_name` / `contains`, ANDed). `contains` is a case-insensitive substring
of the event's failure text — the "page me when a conversation errors with *xyz*" knob. The beat
skips event monitors (`is_event_condition`) and `evaluate_condition` refuses them, so a mis-typed
condition stays silent instead of paging on an empty window.

**What happens.** `services/alert_flow_service.run_flow` walks the DAG and writes one
`MonitorExecution` per run:

1. `domain/alerting/flow.py` resolves the order — dedupe edges → BFS reachability from
   `__rule_trigger__` → Kahn with sorted-id tie-breaks → fall back to `order_index` when there are
   no usable edges (which is what makes an API-created rule run). A node unreachable from the
   trigger is **parked**: saved, shown on the canvas, not executed. A cycle fails the run with a
   plain-English error. `frontend/app/lib/ruleFlow.ts` implements the same three stages — they must
   agree or a rule runs differently than it looked on screen.
2. `domain/alerting/context.py` builds the one variable namespace every template renders against
   (`alert.*`, `agent.slug`, `trace.*`, `gate.*`, `cluster.*`, `metric.*`, `scores`,
   `failing_evaluators`, `failure_reason`). `BASE_INPUTS` is that contract, filtered per trigger for
   the chip panel; `tests/test_alert_flow.py` pins catalog ⇄ context so they cannot drift.
   `services/alert_events.py` assembles the event, and **both** the pipeline hooks and `/test` use
   those builders — a test that built its own context would test the wrong thing.
3. Each step is rendered and run. Six types: `condition` (a Jinja gate; falsy short-circuits the run
   to `skipped`), `slack`, `send_email` (Resend), `webhook` (any verb, `[{key, value}]` headers →
   real headers, templated body), `llm_prompt` (`provider.use_project_key` + `llm_enabled()` inside
   the wrap, optional runtime pydantic model from the user's `output_schema`, `array` → `list[str]`
   or strict providers reject the schema) and `python_expression` (`simpleeval` allowlist, never
   `eval`). Upstream outputs are **positional**: before each step the engine recomputes its
   ancestors and sets `steps = [{result}, …]`, so `steps[0]` means "my first upstream step on this
   branch" — and the canvas's Prior-steps chips are built from the same walk.
4. Every runner returns `(result, error, rendered_config)`. That third element — the POST-Jinja value
   of every field actually sent — is what makes a run self-explanatory in the UI without re-running
   anything, and it is what `step_results` stores alongside `ancestor_step_ids`.

Templates are `jinja2.sandbox.SandboxedEnvironment` because they are user input from a browser, and
every customer-supplied URL passes `assert_public_url` at save time *and* immediately before the
request (a templated URL can only be checked at the second one).

`services/alert_assistant_service.py` drafts a whole rule from a sentence: one
`run_structured_agent` call under `use_project_key`, given the trigger list, the step-config shapes
and the chip catalog, returning trigger + filters + steps which the router turns into a linear
layout. It never emits a destination — the user pastes their own.

A rule with **no steps** falls back to `channels` (`infrastructure/notifications/`: slack, webhook,
email), which is what every row created before flows existed still uses.

### `tracely/otel/` — OTLP → event mapper
| Module | Purpose |
|---|---|
| `attributes.py` | OTLP `AnyValue` decoding + tiny scalar helpers. |
| `types.py` | Observation-type constants + `map_observation_type` (`tracely.observation.type` > OpenInference > `gen_ai.operation.name` > heuristics; includes `THINKING`). |
| `messages.py` | Reassemble the three on-the-wire message shapes (structured / OpenInference flattened / OpenLLMetry legacy) into Tracely's `{role, content:[blocks]}`. |
| `io_field.py` | Resolve a span's `input`/`output` column from the attrs. |
| `usage.py` | Token usage + model parameters + TTFT. |
| `convention.py` | Detect which message convention the span used (drift tracking). |
| `tool_enrichment.py` | Reconstruct TOOL span input/output for instrumentors that don't capture them. |
| `span_mapper.py` | `_map_span` — the central span → event row rule. |
| `parser.py` | `events_from_request`, `parse_otlp_traces`, `parse_otlp_traces_json`. |
| `mapping.py` | Back-compat shim re-exporting the public + commonly-imported private names. |

### `tracely/api/` — FastAPI
| Module | Purpose |
|---|---|
| `main.py` | App factory + middleware + router mount (auth routers mounted per `AUTH_MODE`). |
| `auth.py` (pkg) | `Authorization: Bearer <ingest-key>` → `project_id`. |
| `advisory.py` | Re-export of `services/advisory.py`, which bridges the project's advisory score-names onto the async read paths (one source for every verdict roll-up). |
| `dto/{common,traces,auth}.py` | Pydantic response models (`SpanOut`, `TraceDetail`, `AgentOut`, `IngestResponse`, auth DTOs). |
| `routers/otlp.py` | OTLP ingest. |
| `routers/traces.py` · `sessions.py` · `search.py` | Trace/session/search reads (sessions also serves rolling-summary + conversation-agents). |
| `routers/cases.py` · `gate.py` · `clusters.py` · `analytics.py` | Regression cases, gate, failure clusters, trends. |
| `routers/dashboards.py` | Custom dashboards and the metrics query behind them (`services/metrics_service.py`). |
| `routers/evaluators.py` · `evaluations.py` | Evaluator CRUD (`GET/POST/PATCH/DELETE`), templates, models/cost, template-variables, `@VARIABLE` resolve-preview, AI-generate; SSE on-demand runs. |
| `routers/meta_analysis.py` | Per-agent meta-analysis: list agents, run, fetch latest/by-id, delete. |
| `routers/assistant.py` | The dashboard's chat widget: conversations, one **streamed** turn per POST (`assistant_service.answer_stream`, SSE) on the server's own key, and attachments. |
| `routers/model_providers.py` | Connect, check and disconnect a ChatGPT plan, and list a ChatGPT or local server's models. Needs a signed-in person; an ingest key is refused. |
| `internal_client.py` | `api_call(headers, method, path)` — re-enter our own app over an in-process ASGI transport as the caller. Shared by the MCP server and the assistant's tools, so neither needs a second implementation of an endpoint (or of auth). |
| `services/introspection_service.py` | `record(...)` / `record_async(...)` — wrap a piece of Tracely's own work so it lands as a trace. The async variant exists for the assistant: its emit is a blocking blob+ingest write that would otherwise stall the event loop mid-stream. |
| `services/assistant_tools.py` | The ~30 tools the assistant drives the product with, each one endpoint wrapped: read traces/conversations/clusters/trends/gates, create and patch evaluators, backfill evaluations, author/import/run scenarios, promote and replay regression cases, and the deletes (gated by the system prompt, not by code). |
| `routers/auth.py` | Auth endpoints (common `me`/`logout`/`projects` + mode-specific local/clerk routers). |
| `routers/health.py` | Readiness probe (ClickHouse + Postgres; 503 when either is down) + `/health/queue`, the deployment's own vitals (queue depth incl. prefetched `unacked`, worker liveness, ingest freshness, beat age — 200 unless `?strict=true`). |

## API surface (`backend/tracely/api/routers/`)

| Method · Path | Router | Does |
|---|---|---|
| `POST /v1/traces` | `otlp.py` | OTLP/HTTP ingest (protobuf or JSON) → blob + enqueue. `503` when a dependency is down (exporters resend; a `500` they drop). |
| `GET /api/traces`, `/api/traces/{id}` | `traces.py` | trace list; trace detail (spans + scores + verdict). |
| `GET /api/sessions?evals=true` | `sessions.py` | the thread list, **plus** Tracely's own runs as rows (`internal_kind`, `subject_id`). The one list reader that opts out of the `_REAL` filter. |
| `GET /api/sessions`, `/api/sessions/{thread}` | `sessions.py` | conversations (grouped by `conversation_id`) + per-turn rollups (tokens, input/output split, model, cost, verdict). |
| `GET /api/sessions/{thread}/agents` | `sessions.py` | the conversation's agents — declared (SDK catalog) or derived from spans. |
| `GET /api/sessions/{thread}/replay` | `sessions.py` | the conversation as a playable script (`domain/traces/replay.py`): actors with hierarchy (nesting + DELEGATE edges + agent-named tool calls), events on one relative clock, each with a `station` (desk/computer/library/peer) and — for handoffs — `delegate_to` + `say`. Ships `declared` (the SDK agent-definition catalog — `name`/`description`/`tools[{name, description}]`). Feeds both the `/replay` timeline and the `/fleet` office views. |
| `GET /api/sessions/{thread}/export` · `GET /api/export` | `sessions.py` | one conversation as JSON (the table's copy button); the whole workspace as streamed NDJSON — one line per thread, same shape, paged 200 threads at a time (`limit`, `from_ts`, `to_ts`, `evals`). |
| `GET …/{thread}/rolling-summary` · `…/by-level` · `POST …/generate` | `sessions.py` | the accumulated conversation summary (whole / per-level) + on-demand rebuild. |
| `GET /api/search` | `search.py` | ⌘K search over conversations/issues/cases/gates. |
| `GET /api/stats` · `POST /api/promote` · `GET /api/cases` · `GET /api/cases/{id}` · `DELETE /api/cases/{id}` · `POST /api/cases/{id}/replay` | `cases.py` | dashboard stats; promote a trace → case; case list/detail; delete a case (+ its replays and per-gate verdicts); manual replay. |
| `GET /api/clusters?min_size=N`, `/api/clusters/{id}` · `POST …/rebuild` | `clusters.py` | failure clusters list/detail; trigger `rebuild_clusters`. The list hides clusters seen fewer than `min_size` times (default `CLUSTER_MIN_SIZE`=5, floor 2) — one-off failures are noise. Detail is never filtered. |
| `GET/POST /api/github-repositories` · `DELETE …/{agent_id}` · `GET/POST /api/issues/{id}/fix` · `POST …/fix/refresh` · `POST …/fix/{proposal_id}/pull-request` · `POST …/fix/{proposal_id}/untrack` | `fixes.py` | Propose a fix for an issue and open it as a draft pull request (`services/fix_service.py`, rules in `domain/fixes.py`, client in `infrastructure/github.py`). Signed-in people only; connecting and disconnecting need OWNER/ADMIN. Kept out of the MCP and assistant catalog. |
| `POST /api/gate` · `GET /api/gate/suite` · `GET /api/gates`, `/api/gates/{id}` | `gate.py` | run a gate; fetch the replay suite (cases + inputs + fixtures); gate list/detail. |
| `GET /api/trends` | `analytics.py` | daily traces/failures + gate pass-rate + summary (failure rate, MTTR proxy…). |
| `POST /api/metrics/query` | `dashboards.py` | the query behind a dashboard chart: one measure, an optional time bucket, filters and up to two dimensions, all from the allowlist in `domain/metrics.py`. Built for both stores in `infrastructure/spans/metrics.py`. Ingest key OK. |
| `GET/POST /api/dashboards` · `PUT/DELETE /api/dashboards/{id}` | `dashboards.py` | saved dashboards, shared with the workspace. The starter is served from code. Writes need a signed-in user, and a save names the revision it started from (409 if stale). |
| `GET /api/ops` | `analytics.py` | latency p50/p95/p99 + TTFT, throughput, error rate, tokens/cost — per day, per model, per span name (`async_reader.ops_metrics`). |
| `POST /api/share` · `POST /api/share/revoke` · `GET /api/share/{token}` | `share.py` | mint a public link for one **conversation or CI gate run** (authed) · stop sharing that subject · read it anonymously. The GET has **no auth dependency** — it verifies the token itself and never reaches `resolve_principal`, so a share link can never act as a project key. Every failure is a 404 (invalid, expired, revoked, foreign, wrong kind — one indistinguishable answer). A gate payload is a strict **allow-list**, not the gate view minus secrets: agent name, verdict, counts, case labels, and the *names* of the checks that failed. Never any prompt/response text, judge rationale (`failed_scores` is split at the first colon — the comment quotes the customer's answer), `failed_expectations`, `detail.error`, warnings, model/token/cost/latency, env, branch names (`git_ref` renders only when it matches a SHA), or trace/case/scenario/gate/project ids. Revocation is by subject in `share_revocations` — tokens are stateless, so "stop sharing" is a timestamp every earlier `iat` loses to. |
| `GET /api/evaluators` · `POST /api/evaluators` · `PATCH /api/evaluators/{id}` · `DELETE /api/evaluators/{id}` | `evaluators.py` | evaluator CRUD (POST creates, PATCH partial-updates). |
| `GET /api/evaluators/templates` · `/models` · `/cost` · `/template-variables/{level}` | `evaluators.py` | built-in catalog · selectable judge models · judge cost estimate · `@VARIABLE` catalog for a level. |
| `POST /api/evaluators/resolve` | `evaluators.py` | resolve an advanced `@VARIABLE` prompt against a real trace/thread (live preview, no LLM). |
| `GET /api/evaluators/code` · `POST /api/evaluators/code/test` | `evaluators.py` | can code evaluators run here, and why not · run a draft on recent items in the sandbox without saving (signed-in users only). |
| `POST /api/evaluators/generate` | `evaluators.py` | AI-generate evaluator config from a natural-language prompt. |
| `POST /api/evaluations/run` | `evaluations.py` | on-demand SSE run of an evaluator — streams one score dict per event. |
| `GET /api/evaluations/prompt` | `evaluations.py` | the judge's prompt + reply behind one score cell, read back from that grade's eval recording (`subject`+`level`+`name`, `step` for a step-level column). |
| `GET /api/meta-analyses/agents` · `POST …/run` · `GET …/agent/{id}` · `GET/DELETE …/{id}` | `meta_analysis.py` | per-agent meta-analysis: run, latest-for-agent, fetch/delete. `…/agents` is the shared agent picker (Scenarios, CI gates, Traces, meta-analysis) — only agents that OWN a conversation (`async_reader._TRACE_AGENT`) or already have a scenario/case, never the sub-agent labels older ingest registered. |
| `POST /api/assistant/chat` | `assistant.py` | one turn of the in-app chat widget, as **SSE**: `{message, chat_id?, attachments?, path}` → a stream of `tool` / `tool_done` / `delta` frames and one terminal `done` (`{chat_id, title, reply}`), `disabled` (no assistant model configured) or `error`. It streams because the assistant is an **agent** — it reads traces and writes evaluators to answer, so a turn runs tens of seconds. The **model** runs on **Tracely's own** OpenRouter key (`provider.use_server_key`, `ASSISTANT_MODEL`, default `anthropic/claude-sonnet-5.5` at `medium` reasoning; a workspace can pin its own: `projects.assistant_model`, migration `0039`, `GET/PUT /api/project/assistant-model`, edited under Settings → API keys) — the one LLM call a customer doesn't pay for, so it works in a workspace that brought no key (a deployment with no key of ours falls back to the workspace's own, `provider.use_assistant_key`) — while its **tools** run on the *caller's* credentials, forwarded into our own routers. The **server** owns the transcript (`assistant_chats`), so the conversation survives a new browser; a failed turn is not stored, and neither are tool calls (the stored transcript stays the human conversation). Each turn logs `assistant_usage` with the project id and dollar cost, summed across the whole tool loop, so our spend is attributable. Two guards keep that spend bounded: a **cheap model picks which ~8 of the ~30 tools** a question needs before the expensive one sees any of them (`ASSISTANT_TOOL_SELECTOR_MODEL`, measured at ~68% fewer input tokens), and each **conversation has a USD budget** (`ASSISTANT_BUDGET_USD`, default 1.0 ≈ 200 turns) enforced both before a turn starts and mid-loop, so neither a long chat nor one runaway turn can run up a bill. |
| `GET /api/models/catalog` · `GET/POST /api/project/models` · `DELETE /api/project/models/{id}` | `models.py` | the workspace's own model list. `catalog` searches OpenRouter's public `/models` (`q` over id, name and vendor; `modality` = an input type: image, audio, video, file), served from the same hour-long cache that prices spans (`provider._MODELS_TTL_S`); `reachable: false` when it never loaded. `project_models` (migration `0044`) holds the ids a workspace added; `provider.picker_models` merges them into the built-in list that `/api/evaluators/models` and `/api/project/assistant-model` serve, so every picker reads one list. `POST` checks the id against the catalog (400 unknown, 409 built in, 400 no text output, 503 catalog down) and is allowed without an OpenRouter key; writes carry `require_user`. Removing an id never rewrites a column, audit or scenario that names it. |
| `GET /api/assistant/chats` · `GET/DELETE …/{id}` | `assistant.py` | the caller's conversations (newest first), one in full, or gone. Scoped to project **and** `Principal.user_id` — NULL for ingest keys and dev mode, which share the project's chats. |
| `POST /api/assistant/upload` · `GET /api/assistant/files/{id}` | `assistant.py` | attach a file (≤10 MB) and serve it back. Images reach the model as content blocks and render inline; text-shaped files are inlined into the prompt. Everything else comes back as an opaque download — serving user-uploaded HTML inline on our own origin is stored XSS. |
| `GET /auth/me` · `POST /auth/logout` · `POST /auth/projects` | `auth.py` | current user + logout + project switch (all modes). |
| `POST /auth/register` · `/login` · `/change-password` · `POST/GET /auth/invitations` · `DELETE /auth/invitations/{id}` · `POST /auth/invitations/accept` | `auth.py` | local-mode auth + invitations. |
| `POST /auth/sync` | `auth.py` | Clerk-mode user sync. |
| `DELETE /api/project/data` | `admin.py` | wipe the project: every trace/score in ClickHouse + all derived registry rows (agents, cases, gates, clusters, meta-analyses, summaries, annotations). Keeps configuration — keys, users, evaluators, monitors. Requires `{"confirm": "DELETE"}`. |
| `GET/POST /api/ingest-keys` · `DELETE /api/ingest-keys/{id}` | `ingest_keys.py` | named ingest keys: list (name, prefix, created, last used), create (the value is returned once, stored hashed), revoke. Create and revoke need a signed-in OWNER/ADMIN. |
| `GET /api/user-actions` | `user_actions.py` | the organization's log of user actions, newest first; OWNER/ADMIN only. Filters: `area`, `search`, `since`, `until`, `before`, `limit`. |
| `GET /api/monitors` · `POST /api/monitors` · `GET/PATCH/DELETE /api/monitors/{id}` | `monitors.py` | alert rule CRUD, including `steps` + `flow_layout` (steps are replaced wholesale when present — the canvas is the source of truth while you edit). Writes need `require_user`: a leaked CI key must not re-point where a workspace's alerts go. |
| `GET /api/monitors/step-types` · `/inputs/schema?trigger=` · `/inputs/sample?trigger=&subject_id=` · `/subjects?trigger=` | `monitors.py` | what the editor needs: each step type's declared outputs, the chip catalog for a trigger, that catalog joined with one real subject's values, and the subjects a rule can be tested against. Declared **before** `/{monitor_id}` — a path parameter registered first swallows every literal after it. |
| `GET /api/monitors/{id}/executions` · `POST /api/monitors/{id}/test` | `monitors.py` | the rule's runs with their per-step audit trail · run it now against a chosen subject (real side effects, the same code path the alert uses). A rule with no flow falls back to the channel behaviour: evaluate the window, or send a sample alert. |
| `GET /api/health` | `health.py` | readiness — `200` healthy / `503` when ClickHouse or Postgres is unreachable. |
| `GET /health/queue` | `health.py` | ops self-check on demand: `degraded` + `problems` from `domain/ops/selfcheck.py` (the same verdict the 5-min beat task and the API's own watcher log and alert on). `200` by default — a backlog must not make the orchestrator kill the API; `?strict=true` answers `503` when degraded, for an external uptime monitor. |
| `GET/POST/DELETE /mcp` | `mcp_server.py` | MCP (streamable HTTP): ~11 tools over traces, clusters, evaluators and trends for a coding agent. Not a router — each tool calls the endpoints above in-process over an ASGI transport, forwarding the caller's key, so there is no second implementation of anything and no DB access here. |

Every read/write is scoped by `project_id`, resolved from the `Authorization: Bearer <ingest-key>` header (`auth.get_project_id`).

## Data schemas

- **ClickHouse** (`tracely/ch_migrations/*.up.sql`): `0001_events` — the wide span table (identifiers, timing, agent semantics as **first-class indexed columns** `agent_id/agent_run_id/turn_id/step_id/env`, tool edges, `usage_details`/`cost_details` Maps, `input`/`output`, full `metadata` Map), `ReplacingMergeTree(event_ts, is_deleted)`. `0002_scores` — the `scores` sink (`name, verdict, value, evaluation_level, observation_id, source, …`).
- **Postgres** (`migrations/versions/*`, Alembic): `0001` registry (projects/keys/agents/versions) · `0002` suites/cases/replays · `0003` gate runs/cases · `0004` failure clusters/members/embeddings · `0005` FI extensions · `0006` gate metric columns (latency/tokens/warnings) · `0007` evaluators (user-defined: kind, config, score_name, level, enabled, target_agent/env, sampling) · `0008` auth (users, memberships, invitations) · `0009` meta-analyses · `0010` rolling summaries (per-span accumulating summary) · `0011` conversation agents (SDK-declared catalog) · `0012` backfill `config.advisory` on the answer-quality judge · … · `0026` assistant conversations (the chat widget's transcripts; attachments live in blob storage under the project's prefix).

## Run it

From the repo root (see the [root README](../README.md) for the full quickstart). Local dev (hot reload):
```bash
make infra-up         # clickhouse, postgres, redis, minio
make migrate          # ClickHouse DDL + Alembic (Postgres)
make seed             # default project + ingest key (tracely_dev_key)
make backend          # FastAPI on :8000 (OpenAPI at /docs)
make workers          # Celery worker (the async half of the write path)
make send-trace       # post a sample OTLP trace
make test             # OTLP-mapper + evaluator unit tests (no infra needed)
```
In Docker, the `backend` and `worker` services run this package off a **source volume-mount** (editable install), so a Python edit needs only `docker compose restart backend worker` — **the Celery worker does not hot-reload**, so always restart it after changing worker/eval/FI/mapping code. New Alembic migrations apply via the mounted `migrate` one-shot.

## Tests
`backend/tests/` — unit tests for the OTLP→event mapper, evaluators (all output types, level dispatch, sequential chaining, targeting/sampling), output schema compilation, the `@VARIABLE` template resolver, the advisory verdict policy, the gate/eval contract, rolling summary, meta-analysis statistics, conversation agents, the readiness probe, and SSE streaming. Run with `make test` (no infra needed). CI also runs `ruff check` + this suite + `next build` on every PR (`.github/workflows/ci.yml`).

## Key decisions (and why)

1. **One package, three roles (API · domain · tasks).** The API, the Celery worker, and the CLI all import the same `tracely` domain — no duplicated mapping/DB logic, no drift. (`workers/` is a thin runtime shim.)
2. **Blob-first ingestion.** Durable S3 write *before* enqueue → zero-loss; the queue only ever points at data that already exists.
3. **Server-side batching, not in-process.** `async_insert` instead of Langfuse's in-process writer buffer — correct for a multi-process Celery deployment.
4. **Agent semantics are columns, not metadata.** `agent_id/agent_run_id/conversation_id/turn_id/step_id/env` are indexed ClickHouse columns, so agent-level queries/gating are first-class (Langfuse reconstructs these from strings at read time). [Why](../design/part2-tracely/03-agent-and-trace-data-model.md)
5. **Idempotent writes everywhere.** Deterministic ids + `ReplacingMergeTree` mean re-ingesting a trace or re-evaluating it converges instead of duplicating. The worker retries an accepted batch for about three days; `python -m tracely.services.reingest` re-queues saved bodies whose spans are missing.
6. **The recorded run is the test.** A regression case = a real trace + its fixture bundle + reference trajectory + fail-to-pass contract — no hand-authored datasets. [Why](../design/part2-tracely/05-regression-testing.md)
7. **Hermetic replay by default.** Fixtures record each tool/LLM call's args, output, and error, replayed FIFO so CI is deterministic, offline, and free. `--live` opts out.
8. **Fail-to-pass is the only hard gate.** Cost/latency/token deltas are advisory warnings — they inform without blocking, avoiding flaky gates. [Why](../design/part2-tracely/08-cicd-architecture.md)
9. **Graceful degradation.** No LLM key (`OPENROUTER_API_KEY` / `OPENAI_API_KEY`) → the LLM judge and failure-intelligence agents are skipped (lazy imports), and the rest of the pipeline runs unchanged.
10. **All LLM calls through one provider.** `infrastructure/llm/provider.py` is the single entry point for every LLM call — OpenRouter as the primary backend (any model), OpenAI as fallback — so model/routing changes need one file, not a dozen. The exception is `llm/interactive.py`, for a person's own ChatGPT plan or a local server.
