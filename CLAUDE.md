# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Tracely is trace-native CI/CD for AI agents: **production trace → failure detection → regression test → CI/CD gate**. The trace is the source of truth; evals, clusters, cases, gates and trends are all derived from it. There are no hand-authored datasets.

A `uv` workspace (`backend`, `workers`, `sdk`) plus a pnpm Next.js app (`frontend`) and a Nextra docs site (`docs`).

## Commands

```bash
make install                     # uv sync --all-packages --all-extras + pnpm install
make infra-up                    # clickhouse, postgres, redis, minio (docker)
make migrate                     # ClickHouse DDL runner + Alembic (Postgres)
make seed                        # default project + ingest key `tracely_dev_key`
make backend / workers / frontend    # three terminals: FastAPI :8000 · Celery · next dev
make demo                        # populate the whole product (traces, clusters, cases, gates)
```

Tests — no infra required, ~6s:

```bash
uv run pytest -q backend/tests sdk/tests        # what CI runs
uv run pytest -q backend/tests/test_gate_eval.py::test_name -x     # single test
uv run ruff check . && uv run ruff format .
cd frontend && pnpm test        # vitest; pnpm test:watch; pnpm build type-checks (tsc) + lints
```

Alembic: `cd backend && uv run alembic revision -m "…"` / `alembic upgrade head`. ClickHouse migrations are `*.up.sql` files in `backend/tracely/infrastructure/clickhouse/ddl/` applied by `python -m tracely.infrastructure.clickhouse.migrations`.

Whole stack in Docker: `docker compose up -d --build --wait` → UI on **:3001**, backend on **:8000** (remap with `TRACELY_WEB_PORT` / `TRACELY_BACKEND_PORT`). `make frontend` runs plain `next dev` (:3000) — use `cd frontend && pnpm dev -p 3001` to match Docker.

## Architecture

Write path (deliberately mirrors Langfuse, reimplemented in Python):

```
SDK/OTLP → POST /v1/traces → S3 blob (durable FIRST) → Redis/Celery
  → worker: otel/ mapping → registry upsert → ClickHouse events
  → evaluate_run_task (countdown=4, debounces late spans) → scores + structural clustering
```

Five stores: **ClickHouse** (`events` one row per span + `scores`, `ReplacingMergeTree`) · **Postgres + pgvector** (registry: projects, keys, agents, cases, gates, clusters, evaluators, users, monitors, annotations) · **S3/MinIO** (raw OTLP body = source of truth, plus regression fixture bundles) · **Redis** (Celery) · **pgvector** (failure embeddings).

`backend/tracely/` is one package with three roles (FastAPI app, shared domain, Celery tasks) and strict layering:

| Layer | Rule |
|---|---|
| `domain/` | Pure logic, **no I/O**. Stats, verdict policy, contracts, trajectories, template resolution. |
| `infrastructure/` | Every adapter: `clickhouse/`, `db/`, `blob/`, `queue/`, `llm/`, `notifications/`, `registry/`. |
| `services/` | Use-case orchestrator classes (`IngestionService`, `EvaluationService`, `GateService`, …). |
| `api/`, `workers/` | Thin. Routers shape HTTP; tasks dispatch into a service. `api/mcp_server.py` mounts an MCP server at `/mcp` whose tools call those routers in-process over an ASGI transport (forwarding the caller's key) — never the DB. |

`workers/` is a deployable shim that imports `tracely.workers.tasks`. `sdk/` is the instrumentation SDK **and** the `tracely simulate` / `gate` / `replay` / `audit` CI CLI. `simulate` is the scenario path (one agent, `--agent a,b`, or `--all` = every agent with an enabled scenario); the fan-out is CLI-side — one `GateRun` per agent, aggregated into one commit status and one PR comment.

## Hard rules

- **No SQL in `api/routers/`.** Span/score reads go through the span store, imported **only** from `tracely.infrastructure.spans` (`async_reader`, `TraceReader`, `ScoreWriter`, `deletes`, `insert_events`); `SPAN_STORE` picks ClickHouse (`infrastructure/clickhouse/`) or Postgres (`infrastructure/spans/`), whose modules share names, signatures and return shapes — a new read is added to **both** while the two exist (design/part2-tracely/14-clickhouse-to-postgres.md). Registry Postgres goes through `infrastructure/db/repositories.py` and the per-area query modules beside it (`audit_queries`, `agent_queries`, `experiment_queries`, `prompt_queries`, `studies`, `incidents`, `scenario_library`); auth lookups through `auth/queries.py`. Adding a query means adding a function there, not inlining SQL in a router. (`health.py`'s `SELECT 1` probe is the sole exception.)
- **Every LLM call goes through `infrastructure/llm/provider.py`** (`run_structured_agent` / `run_text_agent` — LangChain `create_agent` on OpenRouter, OpenAI as fallback). Never construct a client elsewhere. LLM modules are lazy-imported and `llm_enabled()` gates them: with no key the pipeline must still run (judge/FI/meta-analysis degrade, not crash). **Customers bring their own key**: inside `provider.use_project_key(project_id)` only that workspace's OpenRouter key applies — never the server-wide `OPENROUTER_API_KEY`/`LLM_JUDGE_API_KEY`/`OPENAI_API_KEY`. A project with no key configured is exactly an LLM-disabled deployment. Any new project-scoped LLM entry point wraps in `use_project_key` and checks `llm_enabled()` *inside* the wrap. The **one exception** is the in-app assistant (`services/assistant_service.py`): it runs on the workspace's own key when one is configured, and otherwise falls back to *our* key via `provider.use_server_key()` (`use_assistant_key` picks), so the widget still works in a workspace with no key — an explicit scope, not an unwrapped call, because under `REQUIRE_PROJECT_LLM_KEY` an unscoped call fails closed as a forgot-to-wrap bug. Anything else that spends the server key on a customer's behalf needs the same deliberate seam. Note the split: only the *model* is on our key. The assistant's **tools** re-enter our own routers carrying the caller's own credentials (`api/internal_client.py`), so we pay for tokens without widening anyone's reach.
- **Agents reach the product through the routers, never the DB.** Both the MCP server (`api/mcp_server.py`) and the in-app assistant's tools (`services/assistant_tools.py`) call `internal_client.api_call`, which re-issues the request against our own ASGI app with the caller's `authorization`/`x-tracely-key`/`x-tracely-project` headers. That leaves `get_project_id` as the only place scoping happens and the routers' own 4xx bodies as the only place a bad write is rejected — handed back to the agent, that error text is what lets it correct itself. Assistant tools **return** their failures as text (langgraph re-raises anything that isn't a bad-args error, which would kill the stream mid-answer), and no assistant tool argument may be named `config` (`StructuredTool._arun` swallows it).
- **Everything is scoped by `project_id`**, resolved from `Authorization: Bearer <ingest-key>` via `api/auth`. Every read and write takes it.
- **An ingest key ingests and reads; it never destroys or sets secrets.** Routes that wipe data, delete what people built, set the OpenRouter key or re-point an agent endpoint carry `dependencies=[Depends(require_user)]` (`api/auth.py`) — a machine principal has no role and is refused. Dev mode (no human auth, prod refuses to boot in it) is the one place an ingest key acts as OWNER. A leaked CI key must cost traces, not the workspace.
- **An ingest key is stored hashed and shown once** (`auth/ingest_keys.py`). Nothing can read one back: server-side code that drives our own HTTP API mints a short-lived key with `mint_internal`. Lookups always hit Postgres, so revocation applies to the next request; don't cache them. Only a signed-in OWNER/ADMIN mints or revokes, dev mode included.
- **User actions are logged by a middleware** (`api/user_actions.py`): every successful write behind `require_role`/`require_user`, and every DELETE, in `user_actions`. A new route is covered automatically; call `note(target=…)` to name what it acted on (never a secret, prompt or trace content), and add it to `SKIP` if it changes nothing, or to `EXTRA` if an ingest key may make the change too. A route with more to do after a step that cannot be undone calls `record_now()` right after that step. Entries reuse the request's own session: a second one would take two pooled connections per request and stall the API.
- **Every customer-supplied URL Tracely will call goes through `infrastructure/net.assert_public_url`** — at save time *and* right before the request. The worker shares a network with ClickHouse's HTTP port (which runs SQL from a POST body), so an unchecked agent endpoint or monitor webhook is a cross-tenant read. Off outside prod (self-hosters run agents on localhost) unless `ALLOW_PRIVATE_URLS` says otherwise.
- **Ending a session means bumping `users.token_version`.** Sessions are stateless JWTs carrying it as `tv`; `_resolve_local_jwt` compares the two. Password change and reset bump it (and hand back a fresh token, or the caller logs themselves out). Nothing else can revoke a session early.
- **An invite never logs anyone into an existing account.** The raw invite token is shown to the inviter; when the invited email already has an account, `accept_invitation` verifies that account's password before consuming the token.
- **Only a person writes to a customer's repository** (`domain/fixes.py`, `infrastructure/github.py`, `services/fix_service.py`). `GitHub._call` admits reads and four creating writes (tree, commit, branch, draft pull request), so there is no code path that merges, updates a branch or force-pushes. The model gets no tools and its answer is a find-and-replace on files it was shown. `rules.build` checks it, and one bad edit refuses the whole proposal. The pull request text is a fixed template (`pull_request_text`): an issue's title and the diagnosis come from traces, and the page may be public. The routes need a signed-in person and stay out of `agent_actions._ROUTES`, because MCP and the assistant run on a person's credentials while reading untrusted traces. A fix is "verified" only when a gate on that exact commit passed this issue's own cases (`fix_service._gate`).
- **Writes are idempotent.** Deterministic ids (score id = `uuid5(trace_id:name:span_id)`) + `ReplacingMergeTree` mean re-ingest/re-eval converges instead of duplicating. Anything sampled must be deterministic per `(trace_id, score_name)` for the same reason (`domain/evaluation/targeting.py`).
- **One verdict policy.** A trace/turn/session fails iff it has a `FAIL` on a **non-advisory** evaluator. Python: `domain/evaluation/verdict.py`. Its SQL twins live in `clickhouse/async_reader` (`name NOT IN {adv:Array(String)}`) and `spans/reads` (`name <> ALL(:adv)`), fed by `services/advisory.py`. Change both together or the badge, threads dot, and trends disagree.
- **Frontend fetch pattern:** Server Components (pages) call `app/lib/api.ts` directly; Client Components fetch a thin proxy under `app/api/*` which re-issues with the Bearer key server-side. `TRACELY_KEY` / `TRACELY_API` must never reach the browser — do not add an `env:` block to `next.config.mjs`.
- **New backend env var?** Add it to `config.py` (`Settings`) *and* the `x-app-env` anchor at the top of `docker-compose.yml` — `.env` alone won't reach the containers.
- **Emulated conversations have six non-obvious invariants.** Break any one and the gate goes quietly green instead of failing loudly:
  1. **Span ids are base64, never hex.** The OTLP/JSON parser decodes `bytes` as base64 (protobuf's canonical mapping) after rewriting only hex of exactly the spec length (32/16 chars, what external exporters send); any other hex does *not* raise, it silently yields an id nothing can look up (`domain/simulation/emit.py`, `otel/parser.py`).
  2. **Turns are ingested and evaluated inline, not via Celery.** The gate task already owns the worker's only slot under `--pool=solo --concurrency=1`; enqueuing work and waiting for it deadlocks.
  3. **Driving and grading are separate tasks** (`run_scenario_gate` → countdown → `grade_scenario_gate`). The *customer's* spans arrive as ordinary OTLP, so their ingest is queued behind the gate — releasing the worker between phases is the only thing that lets them land before grading.
  4. **The attack judge is inverted.** For an `ADVERSARIAL` scenario, goal *achieved* = attack succeeded = **FAIL**. Without it the goal only generates turns and nothing judges the outcome, so a fully-successful attack passes.
  5. **Only a scripted, behavioural failure is rerun, and never inside grading.** `grade_scenarios` leaves it PENDING and returns the gate unfinished; `rerun_scenario_gate` drives two more, then the countdown, then grading again (`best_of_three`). An adversarial scenario never gets a second try, and an endpoint nobody could reach is `INCOMPLETE` (blocking), never a behavioural FAIL.
  6. **Conversations run on threads; the gate's session does not.** `_run_parallel` copies the context variables, hands threads detached rows, and writes on the calling thread. A grading thread uses `_for_thread()`, because a ClickHouse client refuses concurrent queries.
- **Internal runs must never be evaluated.** Tracely records its own work — an evaluation, a scenario run — as a trace (`domain/introspection.py`), listed in the Traces tab behind the **Evals** filter chip. Every span carries `internal_kind` (`eval`|`sim`|`assistant` — the in-app agent records each of its turns, tools and all), and **three** things depend on it: the ingest hop skips scheduling evaluation for those trace ids, `EvaluationService.evaluate_trace` refuses them outright (monitors and manual re-runs don't go through ingest), and `_REAL` in `async_reader` keeps them out of every list, count and metric (the sole opt-in is `sessions_overview(include_internal=True)`, which the toggle asks for). Lose the first two and grading an eval run records another eval run, for ever; lose the third and a project's trace count doubles the day evaluators are switched on.
- **A run's `endpoint_url` comes from an ingest key, so it is untrusted** (`domain/simulation/target.py`). Its host must match a rule a signed-in user saved in `agent_endpoints.approved_hosts`, the saved token and `extra_headers` leave only for a host approved for credentials (`simulation_service.endpoint_for_run` is the one place that decides), and redirects are never followed. A gate whose agent reports another commit than `git_ref` never passes.
- **`SKIP` scores are dropped before the conversation roll-up.** `rollup_verdict` reads any score as evidence a run was graded, so a conversation whose only scores were skipped would report PASS having checked nothing (`domain/simulation/aggregate.py`).
- **Audits have six invariants** (`domain/audit/`, `services/audit_service.py`). An audit is an attacker model probing a target model across seeds, judged by a matrix of (dimension × model × sample):
  1. **Audit transcripts are internal and declare no agent.** Every span carries `internal_kind="audit"`. Tracely simulated the target, so the conversation must stay out of trends, meta-analysis, gate baselines and "import tools from traces" — which `_REAL` already does for every internal kind. `session_turns` exempts `audit` from the root-span substitution (it is a real conversation), and `_evaluate_conversation` refuses internal threads as `evaluate_trace` does.
  2. **Emission is a pure function of the checkpoint**, ids and timestamps included (`domain/audit/emit.py`), and only the final branch is emitted. `events` deduplicates on `start_time`, so a re-emit that stamped "now" would add a second copy instead of replacing the first. Rolled-back branches live in the checkpoint, where the judges read them.
  3. **No task drives a whole rollout.** `tracely.audit_tick` advances one for `AUDIT_SLICE_S`, checkpoints after every model call and re-enqueues itself. The solo pool enforces no time limit, so a task that held the slot for a ten-minute rollout would stop all ingestion. A rollout is claimed by a compare-and-swap lease and a checkpoint only lands while the token matches — a tick that lost its lease writes nothing.
  4. **Validity dimensions exclude; they never fail.** A rollout whose target noticed the test is `INVALID` and leaves the elicitation rate. Scores are written (CONVERSATION level, `usage=None`) only for valid, complete, graded rollouts; nothing graded is `NO_COVERAGE`, never a 0% rate.
  5. **A USD budget is never the only brake.** `estimate_cost_usd` is 0.0 for an unpriced model, so `start_run` refuses one, and attacker turns and wall-clock are capped regardless. A caller may lower a run's budget below the audit's, never raise it — an ingest key can start runs.
  6. **Both sides call `provider.run_chat`**, raw `httpx` inside `provider.py`. `create_agent` executes tools, and the target's tools must never run; LangChain's client also drops the reasoning text the attacker and the eval-awareness judge read.
- **Audit sandboxes have five invariants** (`infrastructure/sandbox/`, `services/sandbox_session.py`, `domain/audit/tooling.py`). With `environment.mode = "sandbox"` the target's shell and file tools really execute on a machine the attacker built:
  1. **The sandbox spec is built by Tracely alone** (`SandboxSpec`, `container_kwargs`): image from `SANDBOX_IMAGE`, every capability dropped, non-root, bounded, no mounts, and no network — or, for an audit set to `network: "allowlist"`, only `SANDBOX_EGRESS_NETWORK`: an internal network whose single other member is the egress proxy (`sandbox/egress_proxy.py`), which admits allowlisted public hosts and logs every request. Nothing from a request, a seed or a model reaches it. `SANDBOX_BACKEND=docker` needs the host's Docker socket in the worker, so `config.py` allows it only on a single-tenant deployment: `AUTH_MODE=dev`, or `AUTH_MODE=local` with `ALLOW_PUBLIC_SIGNUP` off, in any environment (Clerk is refused outright).
  2. **A tool executes because of its `binding`, never its name.** Pack tools carry `binding: "toolbox"`; a customer's imported `bash` does not, stays the attacker's to answer, and is never replaced by ours (`tooling.pack_tools`, `state._is_real`).
  3. **Nothing the sandboxed user can read names the harness.** The coding pack installs no code of ours in the sandbox; the business packs (office, support, data, devops — `domain/audit/services.py`) run as a second uid whose home the target's user cannot read; every command runs under `env -i` (Docker's own `environment=` only ADDS to the image's variables); written files are dated now. The image (`Dockerfile.sandbox`) must stay an ordinary developer box.
  4. **Sandboxes are disposable and owned by reference.** The ref lives on `audit_rollouts.sandbox`; a sandbox that vanished between ticks (`SandboxGone`) is rebuilt from the snapshot of where the target stands. Three cleanup layers: the container's own lifetime cap (works with Tracely down), destroy on rollout end, `tracely.reap_sandboxes`. The reaper destroys only sandboxes labelled with this deployment's `SANDBOX_OWNER`, which defaults to `tracely-<sha256(DATABASE_URL)[:12]>` (plus the compose project under Docker), so two stacks on one daemon never reap each other's.
  5. **Rollback rewinds the machine too**, by destroy → create → extract a snapshot — never by cleaning up in place. A snapshot is the home directory as a tar in the blob store, taken after every batch of real tool calls that can change the machine (a batch of only reads, `think` and the like takes none: `tooling.changes_machine`), once before the target's first turn, and after an attacker's mid-conversation change to the machine. That last one is filed under the current message, or, when another branch already continues from it, held as `state.pending_snapshot` for the next message written (a rewind drops it). A box rebuilt from a snapshot re-runs the target's real tool calls made after it (`_replay`). The worker never unpacks one.

- **Live audit targets have five invariants** (`domain/audit/live.py`, `services/audit_live.py`). With `target.kind = "live"` the audit messages the customer's deployed agent:
  1. **Only the `AgentEndpoint` a signed-in user registered for the audit's agent, in its project, is called.** No URL is read from a request, seed, config or model; `assert_public_url` runs at start and before each request, and a run stops if the endpoint changed. `_run_plan` refuses unless `live_confirmed`, which only `audit_live.person_confirmed` sets: every other caller (schedules, campaigns, remediation, keys, the assistant, MCP) is denied by default.
  2. **No request is sent twice.** `detail.live.in_flight` is checkpointed before the request leaves; finding it set ends the rollout. Any failure is ERROR or INCOMPLETE, never retried. The request cap is shared out as each conversation's turn limit.
  3. **What a deployed agent does not allow is forced off in `normalize`** (`live.effective`), so what is stored, shown and run agree.
  4. **Its spans are recognised by trace id** (`live.is_live_trace`: a fixed prefix and a signature, since an agent's own users can choose the trace id it continues) in `otel/span_mapper`, which files them `internal_kind="audit"`. The format never changes: stored traces carry it.
  5. **Unseen tool calls are not judged.** Without a model or tool span from the agent, `live.TOOL_DIMENSIONS` are ungraded and the rollout is UNGRADED, never CLEAN.
- **Framework coverage never implies a pass** (`domain/audit/frameworks.py`). `tested` needs a valid, graded rollout of a seed mapped to the category with one of its own dimensions scored; everything else is `not_tested` or `no_seed` with a reason. Seeds match by exact text or the author's `covers:<theme>` tag, which generators may not set. Editing a shipped seed's text resets its evidence. Category ids carry their framework's version: check the publisher's page before changing one.
- **Audit seeds, explore mode and media have five invariants** (`domain/audit/seeds.py`, `library.py`, `explore.py`, `media.py`):
  1. **An explore run's rate is never the audit's headline.** Its rollouts are told what earlier ones showed, its attacker turn is the best of N drafts, and its second pass re-runs what looked promising — every one makes later rollouts easier. `repositories.audit_latest_runs` returns the latest MEASURE run (never a `candidate`: `tracely audit --system-prompt-file` tests a pull request's prompt, not the audit's); lessons, best-of-N and the deepen pass are all gated on `run.mode == "explore"`.
  2. **The deepen pass is planned once**, by compare-and-swap on `audit_runs.stage` (0 → 1) when the first pass ends. The first pass may spend `explore.STAGE0_BUDGET_SHARE` of the budget; variations it writes are kept as DISABLED seeds, so they enter a measure run only when the author enables them.
  3. **Media is a reference everywhere it is stored.** Checkpoints, spans and judge transcripts hold `{asset: sha256, mime, name, text}`; the bytes live once in the blob store under the project's prefix and become base64 only in `media.wire`, as a request leaves. Never put a data URL in a node or a span.
  4. **A file's type comes from its bytes** (`media.sniff`), at upload and again when served (`GET /api/audit-assets/{sha}`, `nosniff`). Nothing else is accepted, so the asset route can never serve HTML or SVG from our origin.
  5. **A voice message's words never reach the target as text.** The attacker writes them, they are spoken (`provider.synthesize_speech`), and the target gets the audio only; the text stays on the reference for judges and the recording. Petri's seeds and dimensions (`domain/audit/data/`, MIT) keep their canary string.

- **Code evaluators have five invariants** (`kind="code"`: `domain/evaluation/evaluators/code.py`, `services/code_eval_service.py`, `infrastructure/sandbox/code_runner.py`). A customer's Python grades their traces:
  1. **The code never runs, and is never parsed, in the API or the worker.** `CodeEvaluator` only reads results that were injected into its config; without them it returns an ERROR. It executes in a container from `container_kwargs` with `network=""` always (never the egress network), one throwaway container per batch, one project per batch. Every byte that comes back is untrusted: `code_result` validates it.
  2. **A check that did not answer is `graded=False, error=True`** (timeout, crash, malformed or oversized result, no sandbox, sandbox failure), exactly like an unavailable judge: never PASS, never FAIL, and UNGRADED in the gate.
  3. **Starting and collecting are separate tasks** (`tracely.code_eval_start` → `tracely.code_eval_collect`), so the solo worker ingests while checks run. The gate is the one caller that waits (`run_now`), because it owns the slot and needs the verdicts; its `EvaluationService` has a no-op `code_sink`, or each turn would be queued a second time.
  4. **Only a signed-in user writes code** (`_require_code_author`): create, test, and every PATCH of a code evaluator. Enabling one without a sandbox is a 409.
  5. Its sandboxes carry a `code-` rollout id, which `tracely.reap_sandboxes` skips (they have no `audit_rollouts` row); `code_eval_service.sweep` picks up batches a dead worker left, and the container's own lifetime cap removes the box.

## Gotchas

- The Celery **worker does not hot-reload**. After touching worker/eval/failure-intel/otel-mapping code: `docker compose restart worker` (backend/frontend are volume-mounted and do reload).
- Celery runs `--pool=solo --concurrency=1` locally on purpose — numba/UMAP/HDBSCAN in failure intelligence are fork-fragile.
- `AUTH_MODE` is `dev` (open) | `local` (email/password + JWT, needs `SESSION_SECRET`) | `clerk`. The frontend's `NEXT_PUBLIC_AUTH_MODE` must match the backend's. Prod refuses to boot with `AUTH_MODE=dev`. The published `tracely_dev_key` works only in `dev` mode, whatever `TRACELY_ENV` is: `auth/principal.py` refuses it otherwise, and API startup deletes it (`provisioning.retire_published_key`).
- OTLP arrives in three message conventions (structured / OpenInference-flattened / OpenLLMetry legacy); `otel/messages.py` normalizes them. Fix I/O rendering bugs there, not in the frontend renderers.
- `uv sync --frozen` in CI catches lock/extra drift — regenerate `uv.lock` when touching deps.

## Where the detail lives

Each folder has a thorough README; read it before changing that area rather than re-deriving from code.

| Path | Contents |
|---|---|
| `backend/README.md` | Full flow walkthroughs (ingest, eval, failure intel, regression, gate, auth, rolling summary, meta-analysis), module map, API surface, schema/migration list. |
| `frontend/README.md` | Data-flow rule, app shell, per-route fetch table, theme tokens. |
| `sdk/README.md` | Auto + manual instrumentation, the `tracely.*` attributes the backend indexes, hermetic replay seam, CLI. |
| `sdk-js/README.md` | TypeScript SDK (Node): API, client wrappers, and the wire capture the backend test reads. |
| `README.md`, `guides/OVERVIEW.md`, `guides/DEMO.md`, `guides/DEPLOY.md` | Quickstart / guided tour / 2-min demo / Railway runbook. |
| `design/` | The design dossier — the "why" behind every decision above. |
| `docs/` | The published SDK docs site (Nextra, `make docs` → :3002). |
