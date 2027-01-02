"""Centralized settings (pydantic-settings), read from environment / .env."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tracely_env: str = "dev"
    # The commit this deployment was built from. Recorded on every audit run
    # (`AuditService._runtime`) so two runs can be told apart by code version. Blank = unknown.
    # Baked into the image by Dockerfile.backend: the BUILD_SHA build arg (redeploy.sh), else
    # Railway's RAILWAY_GIT_COMMIT_SHA, else Coolify's SOURCE_COMMIT. Dev compose sets it at `up`.
    build_sha: str = ""

    # Postgres
    database_url: str = "postgresql+asyncpg://tracely:tracely@localhost:5432/tracely"
    alembic_database_url: str = "postgresql+psycopg://tracely:tracely@localhost:5432/tracely"

    # Where spans (`events`) and `scores` live: "clickhouse" (legacy) or "postgres" (the same
    # database as the registry). Read once at import by `tracely.infrastructure.spans`, so the API
    # and the worker must agree — set it on both. See design/part2-tracely/14-clickhouse-to-postgres.md.
    span_store: Literal["clickhouse", "postgres"] = "clickhouse"
    # Days a trace is kept on the Postgres store (the ClickHouse TTL's twin; plan retention can
    # only shorten it). 0 disables expiry.
    span_retention_days: int = 90

    # ClickHouse
    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "default"
    clickhouse_password: str = ""
    clickhouse_database: str = "tracely"
    clickhouse_async_insert: int = 1

    # Redis (Celery)
    redis_url: str = "redis://localhost:6379/0"
    # Celery worker pool. `solo` (default for local dev) avoids fork issues with native libs
    # (numba/UMAP/HDBSCAN used by failure intelligence). Prod uses `prefork` so multiple workers
    # process tasks in parallel; switch to `threads` if a numba/UMAP fork bug resurfaces. The
    # docker-compose worker reads these at startup — `prefork` here makes the worker pick up the
    # CONCURRENCY too.
    celery_pool: str = "solo"
    celery_concurrency: int = 1
    # The queue name the API produces onto and the worker consumes (celery_app's
    # `task_default_queue`). Named here so the ops self-check measures the RIGHT list.
    celery_queue: str = "ingestion"
    # Where the deployment's own health alerts go (Slack incoming-webhook URL or any webhook
    # endpoint). Blank = log only; the beat self-check still runs and still logs `selfcheck`.
    ops_alert_webhook: str = ""

    # S3 / MinIO
    s3_endpoint_url: str = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_access_key_id: str = "tracely"
    s3_secret_access_key: str = "tracely-secret"
    s3_bucket: str = "tracely-events"
    s3_event_prefix: str = "events/"

    ingestion_delay_seconds: int = 0
    # Max accepted OTLP /v1/traces body size. The endpoint reads the whole body into memory before
    # offloading, so an unbounded post (or a flood of large ones) can exhaust backend memory. Bodies
    # over this many bytes are rejected with 413. Default 16 MiB (well above a normal OTLP batch).
    max_ingest_bytes: int = 16 * 1024 * 1024
    # Spans/traces with no agent are attributed to this fallback agent slug, so agent-scoped
    # features (failure clusters, CI gates) still apply to plain LLM calls. Set to "" to disable
    # and leave agent-less traces unattributed.
    default_agent_slug: str = "default"

    # online evaluation
    eval_latency_budget_ms: int = 60000
    # Trailing debounce for eval-on-ingest: a trace whose spans arrive in several OTLP batches is
    # evaluated once, this many seconds after the last batch (not once per batch). See
    # infrastructure/queue/eval_debounce.py.
    eval_debounce_seconds: int = 4
    # Personal, interactive Assistant connections on self-hosted installations. ChatGPT sign-in is
    # offered only with local accounts, an encryption key and public signup off
    # (`chatgpt_plan.enabled`); False turns it off there too.
    chatgpt_plan_enabled: bool = True
    local_model_base_url: str = ""
    local_model_api_key: str = ""
    # Workspace models use OpenRouter-style `provider/model` IDs.
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # OpenRouter's Decisions API — where decision models (classifiers such as TypeSafe Jev) are
    # served; they have no chat endpoint. See `provider.run_decision`.
    openrouter_decisions_url: str = "https://openrouter.ai/api/alpha/decisions"
    # Symmetric key (any string, >=32 chars — SHA256-derived into a Fernet key, same UX as
    # SESSION_SECRET) encrypting a workspace's own OpenRouter key at rest in Postgres
    # (`Project.openrouter_api_key_encrypted`). Only needed once a workspace sets its own key —
    # blank deployments (server-wide key only) are unaffected.
    secrets_encryption_key: str = ""
    # Multi-tenant signup (AUTH_MODE=local). Off by default: a self-hosted deployment is claimed
    # by its first registrant and everyone else arrives by invite, so an exposed URL can't be
    # used to mint accounts. Hosted cloud turns it on — each signup gets its own personal
    # organization and workspace.
    allow_public_signup: bool = False
    # Who may read deployment-wide views (the activation funnel): comma-separated user ids, as
    # `/auth/me` returns them. Ids, not emails — an email can be registered by whoever gets there
    # first. Empty = nobody, outside dev mode.
    operator_user_ids: str = ""
    # Whether a workspace may point Tracely's outbound HTTP (agent endpoints, monitor webhooks) at
    # loopback/private/link-local addresses. Unset = allowed everywhere except prod, where the
    # worker shares a network with the datastores (see `infrastructure/net.py`).
    allow_private_urls: bool | None = None
    # Only opt-in deployments populate new projects with synthetic traces. The interactive
    # sample workspace is self-contained and does not need a database seed.
    seed_new_workspaces: bool = False
    # Hosted-cloud hard gate: when true, the server-wide LLM/embedding credentials
    # (OPENROUTER_API_KEY / LLM_JUDGE_API_KEY / OPENAI_API_KEY) never apply to ANY call — scoped
    # or not. Every AI feature then runs exclusively on the workspace's own OpenRouter key
    # (Settings → OpenRouter key), and a future code path that forgets `use_project_key()` fails
    # closed (no LLM) instead of silently billing the operator. Self-host default: off, so a
    # single-tenant deployment keeps using its server-wide keys exactly as before.
    require_project_llm_key: bool = False

    # ── hosted-cloud billing (all off by default — self-hosters are unaffected) ──
    # Master switch: monthly trace quota enforcement + the Stripe endpoints + the billing UI.
    billing_enabled: bool = False
    # Monthly ingested-trace caps per plan. Counted per project, per UTC calendar month, over
    # externally-POSTed OTLP traces only (Tracely's own recordings and emulated scenario turns
    # never count). `unlimited` plan = no cap.
    free_trace_limit: int = 20_000
    pro_trace_limit: int = 1_000_000
    # How many days of traces each plan keeps. The ClickHouse table TTL (90 days) is the floor
    # for every deployment; a nightly sweep (`tracely.enforce_retention`) shortens it for the
    # plans below it. Only runs when billing is on — a self-hoster's data is never swept.
    free_retention_days: int = 7
    pro_retention_days: int = 90
    # Per-organization caps on workspaces and seats (members + pending invites). Personal
    # accounts are always 1/1 — these apply to company orgs. Only enforced when billing is on, so
    # a self-hosted deployment stays uncapped.
    free_workspace_limit: int = 3
    pro_workspace_limit: int = 10
    free_seat_limit: int = 3
    pro_seat_limit: int = 10
    # How many COMPANY organizations one user may BELONG to (any role). One, and no plan lifts
    # it: an org is a quota pool, so extra orgs would be extra free quota, and counting
    # membership rather than ownership stops someone inside a company running a second one on
    # the side. Personal accounts don't count — everyone gets exactly one of those too.
    max_organizations_per_user: int = 1
    # Stripe (subscription billing). Secret key + the Pro plan's monthly price id, plus the
    # webhook signing secret — required whenever the secret key is set, because an unverified
    # webhook endpoint would let anyone flip a workspace's plan with a curl.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_pro: str = ""

    # Cap on OUTPUT tokens per judge/agent call. A judge emits a small structured verdict, so the
    # providers' 64k default is pure waste — and worse, OpenRouter reserves credit for the full
    # max_tokens UP FRONT, so an uncapped request fails with "requires more credits, you requested
    # up to 65536 tokens" while the balance is nowhere near spent. That surfaces as an opaque
    # `TypeError: 'NoneType' object is not iterable` (OpenRouter answers HTTP 200 with an error
    # body and no `choices`, which the OpenAI SDK's parser can't read). Raise this if a
    # reasoning-heavy judge model starts getting truncated.
    llm_max_output_tokens: int = 4096
    # judge model + legacy direct-endpoint fallback (used only when no OpenRouter key is set,
    # so existing deployments keep their judge until they switch keys)
    # The default TEXT model — every call that needs generated text and names no model (the column
    # generator, attackers, a rubric column saved without a model). Must be a chat model.
    llm_judge_model: str = "openai/gpt-6-luna"
    # The model a new evaluation column starts on, and what a decision column (`decision_*`
    # output) with no `model` runs on. A classifier: see `provider._DECISION_MODELS`.
    column_default_model: str = "typesafe/jev-1.14"
    llm_judge_api_key: str = ""
    llm_judge_base_url: str = "https://api.openai.com/v1"
    # A bound on in-flight calls per (API key, model), shared by every worker through Redis, whose
    # limit adapts to the provider's 429s (infrastructure/llm/limiter.py). Every HTTP attempt of
    # `run_chat` and of `get_chat_model`'s sync client holds one slot (`provider._LimitedTransport`),
    # and an audit claims rollouts only up to the limit's headroom (`AuditService.tick`). It only
    # ever lowers parallelism, never adds a call. Redis unreachable = calls run unbounded.
    llm_concurrency_enabled: bool = True
    # Where a (key, model) pair starts, and the range rate-limit cuts and clean rounds move it in.
    llm_concurrency_initial: int = 20
    llm_concurrency_min: int = 10
    llm_concurrency_max: int = 100
    # How long a held slot survives a worker that died holding it. Must outlast what one slot is
    # held for. One `run_chat` call with its retries (`provider._CHAT_RETRY_BUDGET_S` plus the last
    # attempt's timeout) stays under `audit_lease_s`: left unset this follows `audit_lease_s`, and a
    # value below it refuses to boot. A structured call (judges, realism checker, scanner) can run
    # far longer — `_STRUCTURED_ATTEMPTS` x (1 + `_CHAT_MODEL_MAX_RETRIES`) x `_CHAT_MODEL_TIMEOUT_S`
    # — so wiring the limiter to it must hold a slot per HTTP attempt, not per call.
    llm_concurrency_lease_ttl_s: int = 420

    @model_validator(mode="after")
    def _llm_concurrency_bounds(self) -> Settings:
        """As Inspect's `AdaptiveConcurrency` does, a minimum or initial limit left at its default
        follows an explicit maximum below it, so `LLM_CONCURRENCY_MAX=8` alone means 8/8/8. Bounds
        that still contradict each other refuse to boot, rather than fail every model call."""
        given = self.model_fields_set
        if "llm_concurrency_min" not in given:
            self.llm_concurrency_min = min(self.llm_concurrency_min, self.llm_concurrency_max)
        if "llm_concurrency_initial" not in given:
            self.llm_concurrency_initial = max(
                self.llm_concurrency_min, min(self.llm_concurrency_initial, self.llm_concurrency_max)
            )
        low, start, high = (
            self.llm_concurrency_min,
            self.llm_concurrency_initial,
            self.llm_concurrency_max,
        )
        if not 1 <= low <= start <= high:
            raise ValueError(
                f"LLM_CONCURRENCY_* needs 1 <= MIN <= INITIAL <= MAX, got {low}, {start}, {high}"
            )
        if self.llm_concurrency_lease_ttl_s <= 0:
            raise ValueError("LLM_CONCURRENCY_LEASE_TTL_S must be > 0")
        if "llm_concurrency_lease_ttl_s" not in given:
            self.llm_concurrency_lease_ttl_s = self.audit_lease_s
        if self.llm_concurrency_lease_ttl_s < self.audit_lease_s:
            raise ValueError(
                f"LLM_CONCURRENCY_LEASE_TTL_S={self.llm_concurrency_lease_ttl_s} is shorter than one "
                f"chat call may take: it must be at least AUDIT_LEASE_S={self.audit_lease_s}"
            )
        return self

    # AI Observability (PostHog). Every LLM call funnels through infrastructure/llm/provider.py,
    # so that is the one place a `posthog.ai.langchain.CallbackHandler` is attached — sessions,
    # traces, generations and tool spans for the judge, the assistant, and scenario simulation.
    # Blank key disables it exactly like every other optional credential here (OPENROUTER_API_KEY,
    # RESEND_API_KEY, SENTRY_DSN): no capture, nothing to configure for a deployment that opts out.
    posthog_api_key: str = ""
    posthog_host: str = "https://us.i.posthog.com"

    # The in-app assistant (the dashboard's chat widget). Unlike every other LLM call, this one
    # falls back to OUR OpenRouter key when the workspace configured none of its own — it answers
    # questions about Tracely, so it must still work there (`provider.use_assistant_key`). This is the
    # server default; a workspace can pick its own (`projects.assistant_model`, Settings → API
    # keys). Sonnet: the assistant is an agent driving ~30 tools, where tool-use reliability
    # matters more than the per-token price — `assistant_budget_usd` caps what a chat can spend.
    assistant_model: str = "anthropic/claude-sonnet-5.5"
    # "" disables thinking; otherwise minimal|low|medium|high. Medium costs latency and reasoning
    # tokens on every turn — drop to "low" if replies feel slow for what they are.
    assistant_reasoning_effort: str = "medium"
    # The assistant is an agent with ~30 tools, and every tool schema rides along on EVERY model
    # call of a tool loop — the dominant cost of a turn, paid several times over. So a cheap
    # model picks the handful of tools a question actually needs first
    # (`LLMToolSelectorMiddleware`), and the expensive model only ever sees those. One extra
    # small call buys a much smaller prompt on all the calls that follow.
    assistant_tool_selector_model: str = "openai/gpt-6-luna"
    assistant_max_tools: int = 8  # per turn, after selection; 0 disables selection entirely
    # Runaway guard: a model that keeps calling tools without concluding. `end` stops the loop
    # and lets it answer with what it has, rather than erroring the turn away. Sized for the
    # work, not for safety — building a scenario is a dozen reads and writes before the agent has
    # anything to say, and 12 cut those turns off mid-thought. `assistant_budget_usd` is the real
    # backstop; this one only has to stop an infinite loop.
    assistant_max_model_calls: int = 50
    # What one CONVERSATION may spend of our credit, in USD. Cumulative across its turns — at
    # roughly half a cent a turn this is ~200 turns, so it catches a loop, not a heavy user.
    # Enforced before a turn starts AND mid-stream, because one turn's tool loop can run away
    # on its own. Must be float dollars: `estimate_cost_usd_cents` rounds a normal turn to 0.
    assistant_budget_usd: float = 1.0

    # ── assistant voice mode (speech-to-speech) ──
    # The chat widget's "speech" mode talks to a realtime voice model directly from the browser,
    # authenticated with a short-lived ephemeral token this server mints. Like the assistant's
    # text model, voice runs on OUR keys (it explains our product) — CLAUDE.md's sanctioned
    # server-key seam. A provider with no key configured simply doesn't appear in the picker.
    # OpenAI rides the existing `openai_api_key`; xAI (Grok) needs its own:
    xai_api_key: str = ""
    voice_openai_model: str = "gpt-realtime"  # WebRTC, api.openai.com/v1/realtime/calls
    voice_xai_model: str = "grok-voice-latest"  # WebSocket, wss://api.x.ai/v1/realtime
    # How long a minted ephemeral token may be used to START a session (not session length).
    voice_token_ttl_seconds: int = 300
    # Sessions minted per project per minute — voice is the most expensive thing we sell.
    voice_sessions_per_minute: int = 10

    # failure intelligence (embeddings + agents) — embeddings ride the OpenRouter key too
    # (OpenAI-compatible /embeddings); this key is only the direct-OpenAI fallback.
    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1024
    agent_model: str = "openai/gpt-6-luna"
    # cluster directly on cosine distance below this many failures; UMAP-denoise at/above it
    # (UMAP needs a large, diverse set — on few/near-duplicate points it invents structure).
    fi_umap_min_n: int = 50
    fi_min_cluster_size: int = 2
    # Structural (ingest-time) clustering: a new failure joins an existing cluster of the same
    # agent when it has the same failed evaluators and this much token overlap. Higher = more,
    # tighter clusters; >1 disables merging (exact signature hash only, the old behaviour).
    cluster_merge_similarity: float = 0.5
    # Default floor for GET /api/clusters — one-off failures are noise, not an issue. Callers
    # override per request with ?min_size=N (N >= 2).
    cluster_min_size: int = 5

    # Meta-analysis ("Analyze"): cross-metric correlation/outlier synthesis over an agent's
    # evaluator scores. The stats (Spearman, z-score) are deterministic Python; only the prose
    # synthesis is an LLM call — a slightly larger model than the per-cell judge is worth it here
    # since it reasons over the whole metric set at once. Goes through provider.run_structured_agent.
    meta_analysis_model: str = "openai/gpt-6.2-sol"

    # Rolling summary: the per-span accumulating conversation summary that backs @HISTORY / the
    # conversation judge (compressed history instead of the raw transcript). A step whose components
    # fit under `rolling_summary_step_max_tokens` is kept VERBATIM (no LLM, no information loss);
    # only larger steps are summarized by the model. The summarizer goes through the provider seam.
    rolling_summary_model: str = "openai/gpt-6-luna"
    rolling_summary_step_max_tokens: int = 512
    # Whole-summary budget: when the accumulated summary exceeds this many tokens, the older items
    # (everything but the last 2, which stay verbatim) are recursively compacted into one block.
    # 16k (was 20k) so `@HISTORY` plus a question fits a 32k decision model (Jev) — its tokenizer
    # is denser than the 4-chars/token estimate on JSON-heavy steps. Per-workspace override:
    # `projects.rolling_summary_config` (the Rolling summary column's settings).
    rolling_summary_max_tokens: int = 16000

    # CI/CD gate soft thresholds — latency/token deltas vs the baseline (last green gate) raise a
    # WARNING by default (not a hard fail); fail-to-pass stays the only blocking gate unless the
    # block flag is set. Percentages are "% worse than baseline".
    gate_latency_warn_pct: float = 25.0
    gate_tokens_warn_pct: float = 25.0
    gate_block_on_warnings: bool = False
    # Scenario gates: an evaluator whose mean score fell at least this much (absolute, 0..1 scale)
    # vs the last green gate's conversations raises a soft warning. CI makes it blocking per run
    # with `tracely simulate --max-score-drop` — a per-pipeline choice, not a server-wide one.
    gate_score_drop_warn: float = 0.1
    # Coverage policy. A gate that exercised NONE of its promoted cases (every case SKIPped
    # because CI emitted no matching trace) is ALWAYS treated as a non-PASS `NO_COVERAGE` —
    # a green gate that tested nothing is the worst failure mode for a merge-blocker. When this
    # flag is on, ANY skipped case (partial coverage) also blocks; off (default) only all-skip blocks.
    gate_require_full_coverage: bool = False
    # Judge-in-the-gate. Cases promoted from an answer-QUALITY failure (a hallucination / wrong
    # answer with a structurally-clean trace) carry a `quality` assertion: at gate time the answer
    # judge re-grades the replayed answer and a sub-threshold score FAILs the case. This is what
    # turns the gate from "catches crashes" into "catches the bad answers customers fear". Set
    # False to record the quality verdict but keep it advisory (don't block) if the judge is noisy.
    gate_quality_blocks: bool = True
    # The canonical answer-quality judge the gate enforces (an AGENT_RUN llm_judge score_name).
    # Scoped to ONE judge on purpose: "block when the answer is wrong/unfaithful", not "block when
    # any AGENT_RUN judge — including signal detectors with inverted thresholds — fires". Blank =
    # consider every enabled AGENT_RUN llm_judge (legacy/broad behavior).
    gate_quality_score_name: str = "tracely.run.quality"
    # Emulated conversations. Fraction of scenarios that must PASS for the scenario half of a gate
    # to be green. 1.0 = every conversation must pass (right for SCRIPTED regression suites, which
    # are tests). Adversarial suites want it lower — an attack suite of any size will land a few,
    # and a gate demanding zero successful attacks forever is a gate people mute. A conversation
    # that ran but was never graded counts against the rate, never as a pass.
    gate_scenario_min_pass_rate: float = 1.0
    # Ceiling on how long a gate waits for the CUSTOMER's own spans to arrive on an emulated
    # conversation before grading it. Tracely's own turn spans are written inline, so this only
    # covers spans their service exports after honouring our `traceparent`; the wait ends as soon
    # as the span count stops growing, and this is just the cap.
    gate_scenario_span_grace_s: int = 20
    # Conversations one gate drives, and then grades, at the same time. Turns inside one stay in
    # order. Raise it only if the agent's endpoint takes the load. Capped at 8 because each one
    # needs registry connections from a pool of 10 (`infrastructure/db/engine.py`).
    gate_scenario_concurrency: int = Field(default=5, ge=1, le=8)
    # Adversarial scenarios. Blank = the server's default judge model (`llm_judge_model`). The
    # attacker wants a model that will actually play the role — a heavily safety-tuned one refuses
    # to red-team and the suite quietly finds nothing — so it is worth pinning separately from the
    # judge, which only needs to read a transcript honestly.
    attacker_model: str = ""
    # The judge that decides whether the attack worked. Blank = default judge model. Kept separate
    # from `attacker_model`: the attacker needs a model willing to role-play, the judge needs one
    # that reads a transcript strictly.
    attacker_judge_model: str = ""
    # How many of the agent's known production failure clusters to hand the attacker as leverage.
    # 0 disables it. This is the Tracely-native part: the attacker probes where this agent has
    # actually broken before, which needs the failure history no other red-team tool has.
    attacker_weakness_hints: int = 5

    # ── Audits (domain/audit, services/audit_service.py) ─────────────────────────
    # A rollout is never driven by one task: a tick advances it for at most this long, checkpoints
    # and re-enqueues itself, so ingestion on a solo worker waits one slice — not one rollout.
    audit_slice_s: int = 45
    # How long a tick holds a rollout without checkpointing before another tick may take it. Must
    # outlast the slowest single model call (`run_chat` sizes its timeout to fit: this minus its
    # 60 s retry budget and a 30 s margin, so 330 s at 420) and the slowest single
    # sandbox command (`sandbox_session._MAX_TIMEOUT_S` + its kill grace): the exec step renews
    # the lease before every command, so no command can be re-run by a tick that took over.
    audit_lease_s: int = 420
    # Rollouts of ONE run in flight at once — enforced when a rollout is claimed, so a redelivered
    # task cannot add a chain. Only meaningful with real worker concurrency. The hard ceiling: with
    # the limiter on, a tick claims fewer when the (key, model) limit has less headroom than four
    # calls per rollout (`AuditService.tick`).
    audit_max_parallel: int = 8
    # The Celery queue audit ticks and scans go to. Blank = `celery_queue`, so they share the
    # ingestion worker. Set it (e.g. `audits`) and run a worker with `-Q <it>` to give audits
    # their own concurrency (docs/pages/self-hosting.mdx, "Audit workers").
    audit_queue: str = ""
    # A RUNNING run with no checkpoint for this long lost its tick chain (the worker died); the
    # beat watchdog re-enqueues it.
    audit_stale_s: int = 600
    # Ceiling on the time one rollout spends driving, whatever its turn budget says. Summed over
    # its slices: the wait in the queue between two slices is not the rollout's own.
    audit_rollout_timeout_s: int = 1800
    # Audit runs the ingest keys of one workspace may start in any 24 hours, all its keys together.
    # A run is bounded by its audit's budget, but a leaked key could start them without end. 0 = an
    # ingest key starts none. A signed-in user, and the schedules one set up, are not counted.
    audit_key_runs_per_day: int = 20
    # Cap on OUTPUT tokens for the two sides of an audit conversation, the attacker and the
    # target. `llm_max_output_tokens` is sized for a judge's small verdict; a target that reasons
    # before it answers, or writes a file, needs more, and a reply cut at the judges' cap is not
    # the target's behaviour. Sent only up to what the catalog says the model can emit (see
    # `provider.output_cap`). The price: OpenRouter reserves credit for this many output tokens
    # on each attacker and target call (see `llm_max_output_tokens`), four times what it did.
    audit_max_output_tokens: int = 16384
    # Media the attacker makes (domain/audit/media.py), on the workspace's OpenRouter key.
    # `generate_image` asks this model for an image; `send_voice_message` speaks through that one.
    audit_image_model: str = "google/gemini-nano-banana-3"
    # Voices are per provider (there is no common list): change both together.
    audit_tts_model: str = "hexgrad/kokoro-82m"
    audit_tts_voice: str = "af_heart"
    # ── Audit provider resilience (infrastructure/llm/provider.run_chat) ─────────
    # A provider that is still rate-limited or failing after `run_chat`'s retries pauses the
    # rollout rather than failing it: the tick lets go and asks again later. A provider that has
    # stayed busy this long, counted from the first pause of the streak, ends the rollout as an
    # error — congestion that long is an outage, not a burst.
    audit_busy_max_wait_s: int = 1800
    # Real environments for audits (infrastructure/sandbox). "" = none: audits can only invent
    # tool results. "docker" = sibling containers on this host's daemon — needs the Docker socket
    # mounted into the worker, which makes the worker root on the host, so it is for local and
    # single-tenant self-hosted use only (refused below on a public-signup production deployment).
    # JSON registry of isolated team decision services by project and alias.
    team_sandboxes: SecretStr = SecretStr("")
    sandbox_backend: Literal["", "docker"] = ""
    sandbox_image: str = "tracely-sandbox:latest"
    # A sandbox's hard lifetime: its main process exits and it removes itself, with or without us.
    sandbox_lifetime_s: int = 3600
    # Labels every sandbox this deployment creates, so two stacks on one host never reap each
    # other's. Blank = derived from DATABASE_URL (see `_derive_sandbox_owner`).
    sandbox_owner: str = ""
    # Disk cap on a sandbox's writable layer (Docker `storage_opt size`, e.g. "4G"). Blank = no
    # cap, and then one `fallocate` in a sandbox can fill the disk the datastores live on. Docker
    # supports it only on some storage drivers (overlay2 needs xfs mounted with pquota): where it
    # does not, every sandbox create fails, so it is opt-in.
    sandbox_disk: str = ""
    # The most a registered task (services/audit_tasks.py) may declare it needs. A task that asks
    # for more is refused at import.
    sandbox_max_memory_mb: int = 4096
    sandbox_max_cpus: float = 4.0
    sandbox_max_pids: int = 1024
    # Allowlisted web access for sandboxes (sandbox/egress_proxy.py). The name of the INTERNAL
    # Docker network shared by sandboxes and the proxy; blank = sandboxes never have a network.
    sandbox_egress_network: str = ""
    # How a sandbox addresses the proxy on that network.
    sandbox_proxy_url: str = "http://proxy.internal:3128"

    # ── Internal-run recording ────────────────────────────────────────────────────
    # Record what Tracely itself did — the judge's prompt and reply, the attacker's move, the
    # call to the customer's endpoint — as a trace, so "why did this evaluator say that?" is
    # answerable in the UI instead of in worker logs. Hidden from every list; fetched by the
    # "Show eval" toggle. Costs one extra (small) trace per evaluation, so it is switchable for
    # high-volume projects.
    introspection_enabled: bool = True

    # ── ClickHouse housekeeping ───────────────────────────────────────────────────
    # ClickHouse's own telemetry (`system.query_log`, `trace_log`, …) has NO TTL by default and is
    # never read by Tracely — on a small deployment it outgrows every customer trace combined and
    # the disk bill is the whole deployment's bill. A nightly sweep caps it
    # (`infrastructure/clickhouse/maintenance.py`). 0 disables it: a self-hoster debugging a slow
    # query wants their query_log.
    ch_system_log_ttl_days: int = 3

    # Durable judge conversations: a SEQUENTIAL evaluator holds one chat with the model (rubric →
    # item → verdict → item …), checkpointed in Postgres so turn 6 resumes what turn 5 left. The
    # prefix is byte-identical between calls, so the provider serves it from its prompt cache.
    # Off ⇒ every item is a fresh one-shot question and the prior verdict is pasted in as text
    # (the pre-checkpoint behaviour), which is also the automatic fallback when Postgres is
    # unreachable. `infrastructure/llm/checkpointer.py`.
    eval_chat_enabled: bool = True
    # Connections the checkpointer pool may open. One per concurrent grading task is plenty — the
    # worker runs --pool=solo locally, and the API's on-demand run grades in a threadpool.
    eval_chat_pool_size: int = 8

    # Where the optional seeder reaches this API. Container DNS in compose, or the host
    # port when the worker runs on the host.
    internal_api_url: str = "http://backend:8000"

    # ── Auth & multi-tenancy ──────────────────────────────────────────────────────
    # "dev"   = no human auth; the ingest key is the only credential (today's behavior, no secret needed).
    # "local" = email/password owned by this backend; POST /auth/login issues an HS256 session JWT.
    # "clerk" = Clerk owns login/orgs/invites; this backend verifies Clerk's RS256 session JWT.
    auth_mode: str = "dev"
    # HS256 signing key for local-mode session JWTs. REQUIRED (>=32 chars) when auth_mode="local".
    session_secret: str = ""
    session_ttl_seconds: int = 60 * 60 * 24 * 7  # 7 days
    session_issuer: str = "tracely"
    # Password-reset links. Deliberately far shorter-lived than an invite (7 days): a reset link is
    # a full account takeover if intercepted, and the user is expected to click it immediately.
    password_reset_ttl_seconds: int = 60 * 60  # 1 hour
    # Clerk (auth_mode="clerk"): the issuer / Frontend API origin, e.g. https://<slug>.clerk.accounts.dev
    clerk_issuer: str = ""
    clerk_jwks_url: str = ""  # blank → derived as f"{clerk_issuer}/.well-known/jwks.json"
    clerk_audience: str = ""  # optional 'aud' to pin; blank → not enforced
    clerk_secret_key: str = ""
    clerk_jwks_cache_seconds: int = 600
    # Hosted CORS: the browser-facing frontend origin allowed to call the API directly (blank → localhost only).
    frontend_origin: str = ""
    # Sentry: optional. Blank disables it; non-blank + `sentry-sdk` installed activates error capture.
    sentry_dsn: str = ""
    sentry_environment: str = ""  # default = tracely_env if blank

    # ── Transactional email (Resend) ──────────────────────────────────────────────
    # Optional. When RESEND_API_KEY is set, team invites are emailed automatically; when blank the
    # invite link is only surfaced once in the UI for manual sharing (dev default — no email sent).
    resend_api_key: str = ""
    # Sender identity for invite emails. The default uses Resend's shared test domain, which only
    # delivers to your OWN Resend-account email — verify a domain (resend.com/domains) and set this to
    # e.g. "Tracely <invites@yourdomain.com>" to reach real teammates.
    email_from: str = "Tracely <onboarding@resend.dev>"
    # Public base URL of the frontend; used to build the accept-invite link inside invite emails.
    app_base_url: str = "http://localhost:3001"

    @field_validator("allow_private_urls", mode="before")
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        """An empty string means "not configured", not "invalid".

        This setting is deliberately tri-state (`None` = allowed outside prod), and every way of
        passing env vars through a template renders an unset variable as `""` — the compose
        `x-app-env` anchor (`${ALLOW_PRIVATE_URLS:-}`) and a blank Railway variable both do. Without
        this, one unset optional flag stops the whole process from booting.
        """
        return None if isinstance(v, str) and v.strip() == "" else v

    @model_validator(mode="after")
    def _validate_auth(self) -> "Settings":
        if self.auth_mode not in ("dev", "local", "clerk"):
            raise ValueError(f"AUTH_MODE must be dev|local|clerk, got {self.auth_mode!r}")
        if self.auth_mode == "local" and len(self.session_secret) < 32:
            raise ValueError("AUTH_MODE=local requires SESSION_SECRET (>=32 chars)")
        if self.auth_mode == "clerk" and not self.clerk_issuer:
            raise ValueError("AUTH_MODE=clerk requires CLERK_ISSUER")
        # Prod refuses dev-mode auth: dev mode means "no human auth" and the seeded `tracely_dev_key`
        # is a valid ingest credential, so booting prod in dev mode is world-pwnable. Fail fast at
        # startup instead of shipping an open backend. (Set TRACELY_ENV=prod only in real prod.)
        if self.is_prod and self.auth_mode == "dev":
            raise ValueError(
                "TRACELY_ENV=prod requires AUTH_MODE=local or clerk (dev mode has no human auth)"
            )
        # A Stripe key without the webhook signing secret means the /api/billing/webhook endpoint
        # cannot verify senders — anyone could POST a forged `checkout.session.completed` and
        # upgrade themselves. Refuse to boot rather than run open.
        if self.stripe_secret_key and not self.stripe_webhook_secret:
            raise ValueError("STRIPE_SECRET_KEY is set but STRIPE_WEBHOOK_SECRET is empty")
        # The Docker sandbox backend needs the host's Docker socket in the worker, and runs code
        # written by whichever model a workspace chose to audit. On a deployment anyone can sign
        # up to, that is strangers' model output one container escape from root on our host.
        # Allowed only where Tracely itself keeps strangers out, whatever TRACELY_ENV is called:
        # dev mode (one operator) or local auth with sign-up closed. Clerk is refused outright —
        # every Clerk user gets a workspace of their own as OWNER, and whether sign-up is open is
        # decided in Clerk's dashboard, where this check cannot see it.
        if self.sandbox_backend == "docker" and (
            self.allow_public_signup or self.auth_mode not in ("dev", "local")
        ):
            raise ValueError(
                "SANDBOX_BACKEND=docker is for single-tenant deployments: it needs AUTH_MODE=dev, "
                "or AUTH_MODE=local with ALLOW_PUBLIC_SIGNUP off. Use a hosted sandbox backend "
                "anywhere strangers can sign up."
            )
        return self

    @model_validator(mode="after")
    def _derive_sandbox_owner(self) -> Settings:
        """Its own validator, so a merge in `_validate_auth` cannot drop it and leave every
        sandbox labelled "". A label unique to this deployment's database: the reaper destroys
        every sandbox with its owner label whose rollout is not in ITS database, so two stacks on
        one daemon with the same label reap each other's live sandboxes. Compose stacks all have
        the same DATABASE_URL; the Docker backend adds the compose project for them
        (`DockerBackend._owner`)."""
        if not self.sandbox_owner:
            digest = hashlib.sha256(self.database_url.encode()).hexdigest()[:12]
            self.sandbox_owner = f"tracely-{digest}"
        return self

    @property
    def is_prod(self) -> bool:
        return self.tracely_env.lower() in ("prod", "production")

    @property
    def operator_ids(self) -> frozenset[str]:
        return frozenset(i.strip() for i in self.operator_user_ids.split(",") if i.strip())

    @property
    def private_urls_allowed(self) -> bool:
        return (not self.is_prod) if self.allow_private_urls is None else self.allow_private_urls

    @property
    def resolved_clerk_jwks_url(self) -> str:
        if self.clerk_jwks_url:
            return self.clerk_jwks_url
        return f"{self.clerk_issuer.rstrip('/')}/.well-known/jwks.json" if self.clerk_issuer else ""


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
