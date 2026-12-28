"""The one LLM gateway: every chat-model call in Tracely goes through LangChain's
`create_agent` against OpenRouter.

- `get_chat_model()`  → a `ChatOpenAI` pointed at OpenRouter (`OPENROUTER_API_KEY`); model ids
  are OpenRouter-style `provider/model` (bare ids get an `openai/` prefix). When only the
  legacy `LLM_JUDGE_API_KEY`/`LLM_JUDGE_BASE_URL` are configured we keep honoring them (still
  through LangChain) so existing deployments don't lose the judge until they switch keys.
- `run_structured_agent()` → one-shot `create_agent(..., tools=[], response_format=Model)`
  call returning the validated structured response. This is THE primitive the judge, the
  metric generator, and the failure-intelligence agents build on.
- `use_project_key(project_id)` → a workspace can set its own OpenRouter key (Settings -> LLM
  key) so its eval spend bills to its own account instead of ours. Every project-scoped entry
  point (EvaluationService, FailureIntelService, MetaAnalysisService, RollingSummaryService, the
  evaluator-generation/model-list/cost routers) wraps its work in this; everything above —
  `get_chat_model`, `llm_enabled`, `list_models` — picks it up automatically via
  `effective_openrouter_key()`, so no call site below the wrap needs to know about it.

Heavy imports are lazy so the worker/API start even when the LLM stack isn't exercised.
"""

from __future__ import annotations

import atexit
import contextlib
import contextvars
import functools
import json
import math
import random
import re
import threading
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, AsyncIterator, Callable, Iterator, TypeVar

import structlog

from tracely.config import settings

log = structlog.get_logger()

T = TypeVar("T")

# Optional sink invoked with `{input_tokens, output_tokens, total_tokens, model}` after a call,
# so callers (the judge) can attribute LLM-eval token spend per evaluator.
UsageSink = Callable[[dict], None]

# The current request/task's project OpenRouter key, when `use_project_key()` is active — a
# per-request/per-task ambient override (same safety property `structlog.contextvars` already
# relies on here: each Celery task and each FastAPI request runs in its own copied Context, so
# concurrent projects never see each other's key).
_project_key_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "tracely_project_openrouter_key", default=None
)

# Redis cache of the per-project key, so the eval hot path (one `use_project_key` per trace on
# ingest) doesn't hit Postgres every time. We cache the CIPHERTEXT, never the decrypted key:
# Redis here is the Celery broker, not a secrets store, so a Redis compromise alone must not
# hand over customers' OpenRouter keys — you'd still need SECRETS_ENCRYPTION_KEY. Fernet decrypt
# is microseconds; the Postgres round-trip was the actual cost.
_KEY_CACHE = "tracely:llm:key:{project}"
_KEY_CACHE_TTL_S = 300
_redis_client: Any = None


def _extract_usage(result: dict, model: str | None) -> dict:
    """Sum LangChain `usage_metadata` across the agent's AI messages → a token-usage dict.
    Zeros when a provider doesn't report usage (graceful — spend just shows as 0)."""
    inp = out = 0
    for m in result.get("messages", []) or []:
        um = getattr(m, "usage_metadata", None) or {}
        inp += int(um.get("input_tokens") or 0)
        out += int(um.get("output_tokens") or 0)
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "total_tokens": inp + out,
        "model": _normalize_model((model or settings.llm_judge_model).strip()),
    }

# The built-in model choices offered in every picker: the latest generally available family of
# each big provider (Anthropic, OpenAI, Google, xAI) and nothing else. Any other vendor's model —
# Qwen, MiniMax, open weights — is one a workspace adds itself from OpenRouter's catalog
# (Settings -> API keys -> Models; `project_models`). Verified against the live OpenRouter
# catalog when it is reachable — unavailable ids are dropped, labels upgraded to OpenRouter's
# display names (so these labels are only what you see when the catalog is unreachable).
# `list_models` sorts by label before serving — the pickers show it alphabetically.
#
# Refreshed 2026-12-16 from each provider's own model page; the OpenRouter slug is the provider's
# id under its OpenRouter namespace (Anthropic's with dots, as OpenRouter spells it):
#   OpenAI     https://developers.openai.com/api/docs/models
#   Google     https://aistudio.google.com/docs/models, /docs/latest-model
#   Anthropic  the Claude API model table (claude-fable-5-2, claude-opus-5-5, claude-sonnet-5-5,
#              claude-haiku-5-5)
#   xAI        https://docs.grok.com/docs/models
_CURATED_MODELS: list[tuple[str, str]] = [
    # OpenAI — GPT-6 (Luna → Terra → Sol → Astra, cheap to most capable)
    ("openai/gpt-6-luna", "OpenAI GPT-6 Luna"),
    ("openai/gpt-6.1-terra", "OpenAI GPT-6.1 Terra"),
    ("openai/gpt-6.2-sol", "OpenAI GPT-6.2 Sol"),
    ("openai/gpt-6.3-astra", "OpenAI GPT-6.3 Astra"),
    # Google — Gemini 4 (Hydrogen → Neon → Carbon); no Gemini 4 Flash-Lite exists yet
    ("google/gemini-3.5-flash-lite", "Google Gemini 3.5 Flash Lite"),
    ("google/gemini-4-hydrogen", "Google Gemini 4 Hydrogen"),
    ("google/gemini-4-neon", "Google Gemini 4 Neon"),
    ("google/gemini-4-carbon", "Google Gemini 4 Carbon"),
    # Anthropic — Claude 5 (Haiku → Sonnet → Opus → Fable)
    ("anthropic/claude-haiku-5.5", "Anthropic Claude Haiku 5.5"),
    ("anthropic/claude-sonnet-5.5", "Anthropic Claude Sonnet 5.5"),
    ("anthropic/claude-opus-5.5", "Anthropic Claude Opus 5.5"),
    ("anthropic/claude-fable-5.2", "Anthropic Claude Fable 5.2"),
    # xAI
    ("x-ai/grok-4.3", "xAI Grok 4.3"),
    ("x-ai/grok-4.7", "xAI Grok 4.7"),
]
# An id that leaves this list is never rewritten: a column, audit, scenario or assistant setting
# that names one keeps it and keeps running on it (swapping in a newer model would change results
# without anyone deciding to). Pickers show such an id as "not in the model list", and it stays
# priced in `_FALLBACK_PRICING_USD_PER_MTOK` below.
# Deliberately NOT offered, despite being live on OpenRouter — both fail 100% of the time on the
# structured-output call every judge output type except schema-less `json` uses, so listing them
# would just yield columns that silently produce no scores (the judge swallows the error per
# evaluator). Verified against the live API on 2026-07-30:
#   qwen/qwen3.7-flash   — `structured_outputs: false`; Alibaba downgrades json_schema to
#                          json_object, which then 400s with "'messages' must contain the word
#                          'json' ... to use 'response_format' of type 'json_object'".
#   meta/muse-spark-1.1  — 400 "only `auto` is supported for `tool_choice`"; LangChain's
#                          `response_format` path pins a named/required tool to force the schema.
# Both DO work through `run_text_agent`, so revisit if a free-text-only judge path ever exists.
_STRUCTURED_OUTPUT_INCOMPATIBLE = ("qwen/qwen3.7-flash", "meta/muse-spark-1.1")
# Fallback prices in USD per 1M tokens, used when OpenRouter isn't reachable (or the model id
# isn't in OpenRouter's catalog) so the cost view doesn't read $0.00 in disconnected demos / dev.
# Live pricing always wins when the catalog is reachable.
_FALLBACK_PRICING_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    # ── the built-in list: standard rates from each provider's own pricing page, 2026-12-16
    #    (the short-prompt tier where a page has two) ──
    "openai/gpt-6-luna":               (0.10,  0.50),
    "openai/gpt-6.1-terra":            (1.00,  5.00),
    "openai/gpt-6.2-sol":              (2.00, 10.00),
    "openai/gpt-6.3-astra":            (8.00, 40.00),
    "google/gemini-3.5-flash-lite":    (0.30,  2.50),
    "google/gemini-4-hydrogen":        (1.50,  7.50),
    "google/gemini-4-neon":            (3.00, 15.00),
    "google/gemini-4-carbon":          (4.00, 20.00),
    "anthropic/claude-haiku-5.5":      (0.10,  0.50),
    "anthropic/claude-sonnet-5.5":     (2.00, 10.00),
    "anthropic/claude-opus-5.5":       (4.00, 20.00),
    "anthropic/claude-fable-5.2":      (8.00, 40.00),
    "x-ai/grok-4.3":                   (1.25,  2.50),
    "x-ai/grok-4.7":                   (2.00,  6.00),
    # ── no longer offered, still priced ──
    # Columns saved before a refresh keep their pinned model, and every score recorded with one
    # is priced from here when the catalog is unreachable — dropping a row silently turns that
    # history into $0.00. Rates as pulled from OpenRouter's catalog when each was offered.
    "openai/gpt-6-luna-pro":           (0.10,  0.50),
    "openai/gpt-6-sol":                (2.00, 10.00),
    "openai/gpt-6-sol-pro":            (2.00, 10.00),
    "openai/gpt-6-astra":              (10.00, 50.00),
    "openai/gpt-6-astra-pro":          (10.00, 50.00),
    "openai/gpt-oss-120b":             (0.037, 0.17),
    "google/gemini-3.8-flash":         (0.75,  3.75),
    "google/gemini-3.1-pro-preview":   (2.00, 12.00),
    "anthropic/claude-haiku-4.5":      (1.00,  5.00),
    "anthropic/claude-sonnet-5":       (2.00, 10.00),
    "anthropic/claude-fable-5.1":      (10.00, 50.00),
    "inclusionai/ling-3.0-flash:free": (0.00,  0.00),
    "qwen/qwen3-32b":                  (0.08,  0.28),
    "minimax/minimax-m2.7":            (0.25,  1.00),
    "openai/gpt-5.6-luna":             (0.10,  0.60),
    "openai/gpt-5.4-nano":             (0.20,  1.25),
    "openai/gpt-5.4-mini":             (0.75,  4.50),
    "openai/gpt-5.6-terra":            (1.00,  6.00),
    "openai/gpt-5.4":                  (2.50, 15.00),
    "openai/gpt-5.6-sol":              (5.00, 30.00),
    "openai/gpt-5-mini":               (0.25,  2.00),
    "google/gemini-3.6-flash":         (1.50,  7.50),
    "google/gemini-3.7-flash":         (0.75,  3.75),
    "anthropic/claude-opus-5":         (5.00, 25.00),
    "x-ai/grok-4.5":                   (2.00,  6.00),
    "qwen/qwen3.7-flash":              (0.03,  0.13),
    "meta/muse-spark-1.1":             (1.25,  4.25),
    # Decision models (see `_DECISION_MODELS`): billed per input token only, output is free.
    # https://docs.typesafe.ai/models and https://aistudio.google.com/docs/models/gemini-decision-2
    # (read 2026-12-16).
    "typesafe/jev-1.14":               (0.042, 0.00),
    "typesafe/jev-1.13":               (0.042, 0.00),
    "google/gemini-decision-2":        (0.10,  0.00),
    # https://developers.openai.com/api/docs/guides/decisions: uncached input $0.10/Mtok, output
    # not charged.
    "openai/gpt-6-luna-decisions":     (0.10,  0.00),
}
# Decision models — classifiers, not chat LLMs. OpenRouter serves them on its Decisions API
# (`settings.openrouter_decisions_url`), NOT `/chat/completions`: they read a `state` plus typed
# questions (noul / choice / score) and return calibrated probabilities, never text. LangChain
# can't drive them, so `run_decision` is their only entry point. Static on purpose: OpenRouter's
# public `/models` omits decision-output models entirely (verified 2026-09-27 — only
# `/models/typesafe/jev-1.13/endpoints` knows it), so the catalog can't be the source of truth.
# `context_tokens` is the provider's budget for `state` + one question: Jev's per-question limit
# (32k; 64k per request) and Gemini Decision's input limit (262,144), from the pages above.
# `listed: False` keeps a retired id routed and priced for the columns that saved it, but out of
# the built-in list, so pickers show it as "not in the model list" — never rewritten.
# `wire_id` is what the Decisions API is sent when it differs from our id: OpenAI's only decision
# model is `gpt-6-luna`, the same id as the chat model every text default runs on, so it gets a
# Tracely-only id here. Marking `openai/gpt-6-luna` itself as a decision model would send every
# judge, summary and failure-intelligence call down the Decisions path. Its context is the
# short-context price tier (272k); OpenAI states no separate Decisions limit.
_DECISION_MODELS: dict[str, dict[str, Any]] = {
    "typesafe/jev-1.14": {"label": "TypeSafe Jev 1.14", "context_tokens": 32_000, "listed": True},
    "google/gemini-decision-2": {
        "label": "Gemini Decision 2",
        "context_tokens": 262_144,
        "listed": True,
    },
    "openai/gpt-6-luna-decisions": {
        "label": "GPT-6 Luna (Decisions)",
        "context_tokens": 272_000,
        "listed": True,
        "wire_id": "openai/gpt-6-luna",
    },
    "typesafe/jev-1.13": {"label": "TypeSafe Jev 1.13", "context_tokens": 32_000, "listed": False},
}
_MODELS_TTL_S = 3600
# `by_id`: {model_id: {"name": str, "prompt_per_mtok": float|None, "completion_per_mtok": float|None}}.
# Pricing is per 1M tokens (OpenRouter publishes per-token strings; we multiply by 1M on parse so
# every downstream consumer can do `tokens / 1_000_000 * per_mtok` symmetrically).
_models_cache: dict[str, Any] = {"ts": 0.0, "by_id": None}
# Derived from `_models_cache`, rebuilt when its timestamp moves — see `_price_index`.
_price_index_cache: dict[str, Any] = {"stamp": None, "idx": None}


def _fernet():
    """The Fernet cipher for workspace-secret encryption, keyed off `SECRETS_ENCRYPTION_KEY`
    (any string >=32 chars, SHA256-derived into a valid Fernet key — same UX as SESSION_SECRET,
    no separate keygen step). Raises when unconfigured; callers decide whether that's a hard
    error (saving a key) or a graceful degrade (reading one)."""
    if len(settings.secrets_encryption_key) < 32:
        raise RuntimeError("SECRETS_ENCRYPTION_KEY is not configured on this server (need >=32 chars)")
    from base64 import urlsafe_b64encode
    from hashlib import sha256

    from cryptography.fernet import Fernet

    return Fernet(urlsafe_b64encode(sha256(settings.secrets_encryption_key.encode()).digest()))


def encrypt_secret(plain: str) -> str:
    """Encrypt any workspace-supplied secret for storage. Raises RuntimeError if the server has no
    `SECRETS_ENCRYPTION_KEY` — save endpoints surface that directly rather than storing
    plaintext."""
    return _fernet().encrypt(plain.strip().encode()).decode()


def decrypt_secret(token: str) -> str | None:
    """None on any failure (bad/rotated encryption key, corrupt row) — a broken decrypt must
    degrade to 'no secret configured', never crash the caller."""
    from cryptography.fernet import InvalidToken

    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, RuntimeError, ValueError) as exc:
        log.warning("secret_decrypt_failed", error=str(exc))
        return None


def encrypt_project_key(plain: str) -> str:
    """Encrypt a customer-supplied OpenRouter key for storage
    (`Project.openrouter_api_key_encrypted`)."""
    return encrypt_secret(plain)


def openrouter_key_rejected(key: str) -> bool:
    """True only when OpenRouter itself answers 401 for `key`. An outage or any other status is
    not evidence against the key, so it never blocks saving one."""
    return openrouter_key_status(key) == 401


def openrouter_key_status(key: str) -> int | None:
    """Check authentication without invoking a model or returning provider data."""
    import httpx

    try:
        resp = httpx.get(
            f"{settings.openrouter_base_url.rstrip('/')}/key",
            headers={"Authorization": f"Bearer {key}"},
            timeout=10,
        )
    except (httpx.HTTPError, UnicodeEncodeError) as exc:
        log.warning("openrouter_key_check_failed", error=type(exc).__name__)
        return None
    return resp.status_code


def _decrypt_project_key(token: str) -> str | None:
    return decrypt_secret(token)


def effective_openrouter_key() -> str:
    """The OpenRouter key in effect right now.

    Inside `use_project_key()` that is the project's OWN key and nothing else: a workspace with
    no key configured gets `""`, never the server-wide key. Customers pay for their own eval
    spend. Outside any project scope (CLI scripts, health checks) the server key still applies —
    unless `REQUIRE_PROJECT_LLM_KEY` is on (hosted infra), where server-wide credentials never
    apply to anything: an unscoped call is then a bug that fails closed, not a bill.
    """
    scoped = _project_key_ctx.get()
    if scoped is None:
        return "" if settings.require_project_llm_key else settings.openrouter_api_key
    return scoped


def _redis():
    global _redis_client
    if _redis_client is None:
        import redis

        _redis_client = redis.Redis.from_url(settings.redis_url)
    return _redis_client


# AI Observability. `None` when `POSTHOG_API_KEY` is unset — capture is then a no-op, the same
# way an unset OPENROUTER_API_KEY disables the LLM itself.
_posthog_client: Any = None


def _posthog():
    global _posthog_client
    if _posthog_client is None and settings.posthog_api_key:
        from posthog import Posthog

        _posthog_client = Posthog(
            settings.posthog_api_key,
            host=settings.posthog_host,
            enable_exception_autocapture=True,
        )
        atexit.register(_posthog_client.shutdown)
    return _posthog_client


def _posthog_callbacks(session_id: str | None, distinct_id: str | None) -> list:
    """The LangChain `callbacks` list for one `create_agent` call: a PostHog `CallbackHandler`
    when AI Observability is configured, empty otherwise (LangChain treats an empty list the same
    as none). `$ai_provider` is forced to "openrouter" — every call here goes through OpenRouter's
    OpenAI-compatible endpoint (`get_chat_model`), and the wrapper would otherwise report "openai"
    for models that are anything but, mispricing and mislabeling every non-OpenAI call."""
    client = _posthog()
    if client is None:
        return []
    try:
        from posthog.ai.langchain import CallbackHandler

        properties: dict[str, Any] = {"$ai_provider": "openrouter"}
        if session_id:
            properties["$ai_session_id"] = session_id
        # privacy_mode: usage, model and latency only, never `$ai_input` / `$ai_output_choices`.
        # These calls carry whole audit transcripts, attacker and judge prompts, images and
        # customers' production traces, none of which belongs in an analytics project.
        return [CallbackHandler(client=client, distinct_id=distinct_id, properties=properties,
                                privacy_mode=True)]
    except Exception as exc:  # observability must never take the model call down with it
        log.warning("posthog_ai_handler_unavailable", error=str(exc))
        return []


def _encrypted_key_for(project_id: str) -> str | None:
    """This project's ENCRYPTED OpenRouter token, or None when it has none.

    Redis-cached, including the negative result — "this workspace has no key of its own" is the
    common case and would otherwise pay a Postgres round-trip per evaluated trace. Any Redis
    error falls straight through to Postgres (cache is an optimization, never a dependency)."""
    cache_key = _KEY_CACHE.format(project=project_id)
    try:
        hit = _redis().get(cache_key)
        if hit is not None:
            return hit.decode() or None  # b"" is the cached "no key configured"
    except Exception:
        pass

    from tracely.infrastructure.db import repositories as repo
    from tracely.infrastructure.db.engine import SyncSessionLocal

    with SyncSessionLocal() as s:
        proj = repo.project_get(s, project_id)
        encrypted = (proj.openrouter_api_key_encrypted if proj else None) or None

    try:
        _redis().setex(cache_key, _KEY_CACHE_TTL_S, encrypted or "")
    except Exception:
        pass
    return encrypted


def invalidate_project_key(project_id: str) -> None:
    """Drop the cached token so a workspace setting/clearing its key takes effect on the next
    evaluation instead of up to `_KEY_CACHE_TTL_S` later. Best-effort: if Redis is unreachable the
    TTL is the backstop, so a missed invalidation self-heals in 5 minutes."""
    try:
        _redis().delete(_KEY_CACHE.format(project=project_id))
    except Exception as exc:
        log.warning("project_key_invalidate_failed", project_id=project_id, error=str(exc))


@contextlib.contextmanager
def use_project_key(project_id: str) -> Iterator[None]:
    """Scope every provider.py call inside the block to `project_id`'s own OpenRouter key when
    one is configured — server-wide key otherwise. Wrap any project-scoped entry point that ends
    up calling get_chat_model/run_structured_agent/run_text_agent/list_models/llm_enabled (the
    judge, failure intelligence, meta-analysis, rolling summary, evaluator generation).

    No key configured (or a failed lookup) means NO LLM for that work — it degrades exactly like
    an unconfigured deployment (`llm_enabled()` false) rather than silently spending our credit.
    """
    key: str | None = None
    try:
        encrypted = _encrypted_key_for(project_id)
        if encrypted:
            key = _decrypt_project_key(encrypted)
    except Exception as exc:  # fail closed: a lookup hiccup must not spend the server key
        log.warning("project_key_lookup_failed", project_id=project_id, error=str(exc))

    token = _project_key_ctx.set(key or "")  # "" = scoped, no key (distinct from None = unscoped)
    try:
        yield
    finally:
        _project_key_ctx.reset(token)


@contextlib.contextmanager
def use_server_key() -> Iterator[None]:
    """Scope this block to TRACELY'S OWN OpenRouter key, deliberately.

    The default for work done ON a customer's data is `use_project_key` — they pay for their own
    eval spend. This is the explicit opposite, for features that are OURS rather than theirs: the
    in-app assistant answers questions about the product, so billing it to the customer's key
    (and going dark for every workspace that hasn't configured one) would be wrong.

    It has to be an explicit scope rather than "just don't wrap it": under
    `REQUIRE_PROJECT_LLM_KEY` an *unscoped* call is a path that FORGOT `use_project_key`, and
    fails closed on purpose. "We pay for this one" must not look like that bug.
    """
    if not settings.openrouter_api_key:
        yield  # nothing to pin — unscoped rules apply (legacy direct endpoint, or disabled)
        return
    token = _project_key_ctx.set(settings.openrouter_api_key)
    try:
        yield
    finally:
        _project_key_ctx.reset(token)


@contextlib.contextmanager
def use_assistant_key(project_id: str) -> Iterator[bool]:
    """The in-app assistant's scope: the workspace's OWN key when it configured one
    (`use_project_key`), otherwise OURS (`use_server_key`), so the widget still works in a
    workspace that brought no key. A workspace that set a key gets every LLM call on it, the
    assistant included — and never pays for a broken server key it cannot see or fix.

    Yields True when the block runs on OUR credit, so a caller can hold that spend to a budget."""
    with use_project_key(project_id):
        if llm_enabled():
            yield False
            return
    with use_server_key():
        yield True


def project_scoped() -> bool:
    """True inside `use_project_key()` — i.e. server-wide credentials do not apply here."""
    return _project_key_ctx.get() is not None


def llm_enabled() -> bool:
    """Whether an LLM credential applies to the work being done right now — the project's own
    OpenRouter key inside `use_project_key()`, the server-wide keys outside it. Under
    `REQUIRE_PROJECT_LLM_KEY` the server-wide keys count for nothing, so unscoped work is
    always disabled."""
    if project_scoped():
        return bool(effective_openrouter_key())
    if settings.require_project_llm_key:
        return False
    return bool(settings.openrouter_api_key or settings.llm_judge_api_key)


def _normalize_model(model: str) -> str:
    """OpenRouter ids are `provider/model`; bare OpenAI-style ids get the `openai/` prefix."""
    return model if "/" in model else f"openai/{model}"


def default_model_id() -> str:
    """The default TEXT model (normalized OpenRouter id): what any call that needs generated text
    uses when it names no model — the column generator, scenario attackers, a rubric column saved
    without a model. Never a decision model, which produces no text."""
    return _normalize_model(settings.llm_judge_model.strip())


def default_column_model_id() -> str:
    """The model a NEW evaluation column starts on, and what a decision column with no `model`
    runs on: the configured decision model (TypeSafe Jev) — when a Decisions API is reachable,
    i.e. an OpenRouter key is in scope. Without one the text default, so the form never offers a
    model that cannot run."""
    column = _normalize_model(settings.column_default_model.strip())
    if effective_openrouter_key() and column in _DECISION_MODELS:
        return column
    return default_model_id()


def _per_mtok(raw: Any) -> float | None:
    """OpenRouter's `pricing.prompt`/`pricing.completion` are USD-per-token strings (e.g.
    "0.00000015" = $0.15/Mtok). Convert to USD-per-million-tokens (the unit our cost math uses).

    "0" is a free model and reads 0.0 — priced, at nothing. None only for a field that is missing,
    unparseable, or negative (OpenRouter's "-1" = a variable price, e.g. `openrouter/auto`), so
    "unknown price" stays distinct from "$0.00". Audits and the assistant budget refuse None."""
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v * 1_000_000.0 if math.isfinite(v) and v >= 0 else None


def _openrouter_models() -> dict[str, dict]:
    """`{model_id: {name, prompt_per_mtok, completion_per_mtok, ...}}` from OpenRouter's /models,
    cached for an hour. `supported_parameters` is the model's list as given, or None when the
    catalog gives none (unknown, not "supports nothing"). On a failed refresh the last-known
    catalog keeps serving (with a 60s retry cooldown so outages don't stack 10s-timeout fetches
    on every modal open).

    Deliberately does NOT require a key: `/models` is a public catalog, and it is what prices
    every ingested span (`resolve_rate`). Gating it on a key meant a self-hosted deployment with
    no LLM configured showed $0.00 for all spend — the pricing of a model has nothing to do with
    whether *we* can call it. A key is still sent when there is one."""
    now = time.monotonic()
    if _models_cache["by_id"] is not None and now - _models_cache["ts"] < _MODELS_TTL_S:
        return _models_cache["by_id"]
    if now < _models_cache.get("retry_at", 0.0):
        # The last fetch failed under a minute ago. Holds with no copy at all too: unreachable
        # since boot, every span batch and picker lookup would otherwise wait out its own timeout.
        return _models_cache["by_id"] or {}
    key = effective_openrouter_key()
    try:
        import httpx

        resp = httpx.get(
            f"{settings.openrouter_base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=10,
        )
        resp.raise_for_status()
        by_id: dict[str, dict] = {}
        for m in resp.json().get("data", []):
            mid = m.get("id")
            if not mid:
                continue
            pricing = m.get("pricing") or {}
            ctx = m.get("context_length")
            out = (m.get("top_provider") or {}).get("max_completion_tokens")
            by_id[str(mid)] = {
                "name": str(m.get("name") or mid),
                "prompt_per_mtok": _per_mtok(pricing.get("prompt")),
                "completion_per_mtok": _per_mtok(pricing.get("completion")),
                "cache_read_per_mtok": _per_mtok(pricing.get("input_cache_read")),
                "cache_write_per_mtok": _per_mtok(pricing.get("input_cache_write")),
                "context_length": int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None,
                "max_output_tokens": int(out) if isinstance(out, (int, float)) and out > 0 else None,
                "output_modalities": list(
                    (m.get("architecture") or {}).get("output_modalities") or []
                ),
                "input_modalities": list(
                    (m.get("architecture") or {}).get("input_modalities") or []
                ),
                "supported_parameters": (
                    [str(x) for x in m["supported_parameters"]]
                    if isinstance(m.get("supported_parameters"), list) else None
                ),
            }
        _models_cache.update(ts=now, by_id=by_id)
        return by_id
    except Exception as exc:
        log.warning("openrouter_models_fetch_failed", error=str(exc))
        # serve stale (or nothing) and retry in 60s instead of on every request
        _models_cache["retry_at"] = now + 60
        return _models_cache["by_id"] or {}


def _price_key(model_id: str) -> str:
    """Canonical lookup key for a model id.

    `.` and `_` fold to `-` because the same model is spelled differently by whoever reports it:
    OpenRouter lists `anthropic/claude-sonnet-4.5` while Anthropic's own API — and therefore its
    instrumentor — says `claude-sonnet-4-5-20250929`. Without folding, no Anthropic span is ever
    priced.
    """
    return (model_id or "").strip().lower().replace(".", "-").replace("_", "-")


def warm_pricing_catalog() -> int:
    """Preload OpenRouter's model catalog at process start; returns how many models it holds.

    Every ingested span is priced against this, so without a warm-up the first OTLP batch after a
    restart pays for the fetch — and if that fetch times out, a whole batch of spans is written
    with no cost and never revisited. Best-effort by design: a failure here logs and leaves the
    static fallback in play, it never blocks startup.
    """
    try:
        count = len(_openrouter_models())
        log.info("pricing_catalog_loaded", models=count)
        return count
    except Exception as exc:  # noqa: BLE001 — pricing must never take a process down
        log.warning("pricing_catalog_warm_failed", error=str(exc))
        return 0


def _price_index() -> dict[str, tuple[float | None, ...]]:
    """`{lookup_key: (prompt, completion, cache_read, cache_write)}` per-Mtok rates, built from the live catalog plus the
    static fallback, keyed by BOTH the full OpenRouter id (`openai/gpt-4o`) and its bare tail
    (`gpt-4o`) — instrumentors report whichever they feel like. Rebuilt only when the underlying
    catalog cache turns over, so the ingest path does a dict lookup, not a rebuild, per span."""
    stamp = _models_cache["ts"]
    if _price_index_cache.get("stamp") == stamp and _price_index_cache.get("idx") is not None:
        return _price_index_cache["idx"]
    idx: dict[str, tuple[float | None, ...]] = {}

    def put(key: str, rate: tuple[float | None, ...]) -> None:
        key = _price_key(key)
        # First writer wins: the live catalog is registered before the static fallback, and a
        # full id before the bare tail it shares with other providers' models.
        if key and key not in idx:
            idx[key] = rate

    for mid, info in _openrouter_models().items():
        rate = (
            info.get("prompt_per_mtok"),
            info.get("completion_per_mtok"),
            info.get("cache_read_per_mtok"),
            info.get("cache_write_per_mtok"),
        )
        put(mid, rate)
        put(mid.split("/")[-1], rate)
    for mid, (p_in, p_out) in _FALLBACK_PRICING_USD_PER_MTOK.items():
        put(mid, (p_in, p_out, None, None))
        put(mid.split("/")[-1], (p_in, p_out, None, None))
    _price_index_cache.update(stamp=stamp, idx=idx)
    return idx


def resolve_rate(model_id: str) -> tuple[float | None, float | None] | None:
    """`(prompt_per_mtok, completion_per_mtok)` for a model id **as a tracer reported it**, or
    None when it isn't in the catalog. See `_resolve_rates`."""
    hit = _resolve_rates(model_id)
    return (hit[0], hit[1]) if hit else None


def resolve_cache_rate(model_id: str) -> tuple[float | None, float | None] | None:
    """`(cache_read_per_mtok, cache_write_per_mtok)` — OpenRouter's `input_cache_read` /
    `input_cache_write`; None entries where the catalog publishes none."""
    hit = _resolve_rates(model_id)
    return (hit[2], hit[3]) if hit else None


def _resolve_rates(model_id: str) -> tuple[float | None, ...] | None:
    """The four per-Mtok rates for a model id **as a tracer reported it**.
    None when it isn't in the catalog.

    Not `model_pricing`, which normalizes a bare id by prefixing `openai/` — fine for a judge
    model we chose, wrong for ingest, where a bare `claude-3-5-sonnet` from an Anthropic
    instrumentor would become `openai/claude-3-5-sonnet` and price at zero. This tries, in order:
    the id as given, the bare tail, the id minus a trailing date/version qualifier
    (`gpt-4o-2024-11-20` → `gpt-4o`), and finally the longest catalog key it starts with.
    """
    raw = _price_key(model_id)
    if not raw:
        return None
    idx = _price_index()
    bare = raw.split("/")[-1]
    for candidate in (raw, bare, raw.split(":")[0], bare.split(":")[0]):
        hit = idx.get(candidate)
        if hit:
            return hit
    # Trailing qualifiers: providers stamp dated snapshots (`-2024-11-20`, `-20250929`,
    # `-latest`, `-v2`) that the catalog lists only in their base form.
    parts = bare.split(":")[0].split("-")
    for cut in range(len(parts) - 1, 0, -1):
        hit = idx.get("-".join(parts[:cut]))
        if hit:
            return hit
    return None


def _openrouter_model_names() -> dict[str, str]:
    """Back-compat shim: `{model_id: display_name}` projected from `_openrouter_models()`."""
    return {mid: info["name"] for mid, info in _openrouter_models().items()}


def model_pricing(model_id: str) -> tuple[float | None, float | None]:
    """`(prompt_per_mtok, completion_per_mtok)` in USD per 1M tokens for `model_id`.

    Priority: live OpenRouter catalog → static fallback table → `(None, None)` for unknown
    models. Normalizes bare ids the same way `get_chat_model` does (`openai/` prefix), so callers
    can pass whatever the judge stamped on the score metadata."""
    mid = _normalize_model((model_id or "").strip())
    if not mid:
        return None, None
    live = _openrouter_models().get(mid)
    if live:
        return live.get("prompt_per_mtok"), live.get("completion_per_mtok")
    fb = _FALLBACK_PRICING_USD_PER_MTOK.get(mid)
    if fb:
        return fb
    return None, None


def has_known_price(model_id: str) -> bool:
    """Whether both the prompt and the completion price of `model_id` are known.

    A USD budget bounds a model only when this holds: `estimate_cost_usd` bills an unknown side at
    $0, so a model with one side unknown spends that side outside the budget. A free model ("0" on
    both sides) is priced; a variable price ("-1", as for `openrouter/auto`) or a missing one is
    not.

    Args:
        model_id: The model id, in any form `model_pricing` accepts.

    Returns:
        True when neither side of `model_pricing(model_id)` is None.
    """
    return None not in model_pricing(model_id)


def estimate_cost_usd_cents(model_id: str, input_tokens: int, output_tokens: int) -> int:
    """Per-call cost in **integer USD cents** (no floats stored downstream → no rounding drift).
    Returns 0 when pricing is unknown — caller's responsibility to surface "no price" distinctly."""
    pin, pout = model_pricing(model_id)
    if pin is None and pout is None:
        return 0
    dollars = (input_tokens * (pin or 0.0) + output_tokens * (pout or 0.0)) / 1_000_000.0
    return int(round(dollars * 100))


def estimate_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    """Per-call cost in **USD as a float** — the budget twin of `estimate_cost_usd_cents`.

    Both exist on purpose. Scores store integer cents so repeated arithmetic can't drift; a
    spend cap cannot use them, because a normal assistant turn costs about half a cent and
    `int(round(0.47))` is 0 — accumulate that and the cap never fires however long the loop runs.
    """
    pin, pout = model_pricing(model_id)
    if pin is None and pout is None:
        return 0.0
    return (input_tokens * (pin or 0.0) + output_tokens * (pout or 0.0)) / 1_000_000.0


def estimate_cost_usd_cached(
    model_id: str, input_tokens: int, output_tokens: int,
    cache_read_tokens: int = 0, cache_write_tokens: int = 0,
) -> float:
    """`estimate_cost_usd` for a call whose input was partly served from, or written to, the
    provider's prompt cache. `input_tokens` counts every input token, cached ones included (as
    `run_chat`'s usage does); the cached parts are billed at the catalog's cache prices
    (`resolve_cache_rate`), or at the input price where the catalog publishes none.

    Without it a cached history is billed at the full input rate, and since the budget keeps the
    larger of that and the provider's own figure, cache savings would never reach the brake."""
    cached = cache_read_tokens + cache_write_tokens
    if cache_read_tokens < 0 or cache_write_tokens < 0 or cached > input_tokens:
        raise ValueError(
            f"cache tokens (read {cache_read_tokens}, write {cache_write_tokens}) must be "
            f"non-negative parts of the {input_tokens} input tokens"
        )
    uncached = estimate_cost_usd(model_id, input_tokens - cached, output_tokens)
    if not cached:
        return uncached
    pin, pout = model_pricing(model_id)
    if pin is None and pout is None:
        return 0.0  # unpriced, as `estimate_cost_usd` reports it
    read, write = resolve_cache_rate(model_id) or (None, None)
    read = (pin or 0.0) if read is None else read
    write = (pin or 0.0) if write is None else write
    return uncached + (cache_read_tokens * read + cache_write_tokens * write) / 1_000_000.0


def model_info(model_id: str | None) -> dict[str, Any]:
    """What the judge needs to know about a model before calling it: `{id, kind, context_tokens}`.

    `kind` is "decision" for a classifier served on the Decisions API (`run_decision`) and "llm"
    for everything the chat path serves. `context_tokens` is the input budget the context gate in
    `domain/evaluation/budget.py` checks against — from `_DECISION_MODELS` for a decision model,
    from the live catalog's `context_length` otherwise, None when unknown (unknown never blocks a
    call: the provider's own rejection is the backstop)."""
    mid = _normalize_model((model_id or settings.llm_judge_model).strip())
    if mid in _DECISION_MODELS:
        return {"id": mid, "kind": "decision", "context_tokens": _DECISION_MODELS[mid]["context_tokens"]}
    live = _openrouter_models().get(mid) or {}
    kind = "decision" if "decisions" in (live.get("output_modalities") or []) else "llm"
    return {"id": mid, "kind": kind, "context_tokens": live.get("context_length")}


def output_cap(model_id: str | None, wanted: int) -> int:
    """The `max_tokens` to send for a call that wants up to `wanted` output tokens: `wanted`, but
    never more than the catalog says the model can emit. A model the catalog does not describe
    is held to `llm_max_output_tokens`, the cap every call has without this: asking a model for
    more than it can emit is a 400 on several providers, so the larger cap needs a known limit.
    A routing variant (`vendor/model:nitro`) that the catalog does not list takes its model's."""
    mid = _normalize_model((model_id or settings.llm_judge_model).strip())
    catalog = _openrouter_models()
    known = (catalog.get(mid) or catalog.get(mid.split(":", 1)[0]) or {}).get("max_output_tokens")
    return min(wanted, known) if known else min(wanted, settings.llm_max_output_tokens)


def is_decision_model(model_id: str | None) -> bool:
    return bool(model_id) and model_info(model_id)["kind"] == "decision"


def list_models() -> list[dict[str, Any]]:
    """The curated judge-model choices for the evaluator UI: `[{id, label, kind,
    context_tokens}, …]`. Verified against the live OpenRouter catalog when reachable; the static
    list otherwise — narrowed to `openai/*` when only the legacy direct OpenAI-compatible endpoint
    is configured (other providers' ids can't be served there).

    Decision models (`kind="decision"`) are appended only with an OpenRouter key in scope — the
    legacy endpoint has no Decisions API. Pickers that need a text-producing model (scenarios,
    alert summaries, a column's context fallback) filter on `kind`."""
    curated = _CURATED_MODELS
    key = effective_openrouter_key()
    if not key:
        # Legacy direct OpenAI-compatible endpoint: only ids api.openai.com actually serves.
        curated = [(mid, label) for mid, label in curated if mid.startswith("openai/")]
    available = _openrouter_model_names()
    catalog = _openrouter_models()

    def llm(mid: str, label: str) -> dict[str, Any]:
        return {"id": mid, "label": available.get(mid, label), "kind": "llm",
                "context_tokens": (catalog.get(mid) or {}).get("context_length")}

    out = [llm(mid, label) for mid, label in curated if mid in available] if available else []
    if not out:
        out = [llm(mid, label) for mid, label in curated]
    if key:
        out += [
            {"id": mid, "label": d["label"], "kind": "decision", "context_tokens": d["context_tokens"]}
            for mid, d in _DECISION_MODELS.items()
            if d["listed"]
        ]
    return _by_label(out)


def _catalog_entry(mid: str, info: dict[str, Any]) -> dict[str, Any]:
    """One OpenRouter catalog model as the settings search shows it."""
    return {
        "id": mid,
        "name": info.get("name") or mid,
        "vendor": mid.split("/")[0],
        "context_length": info.get("context_length"),
        "prompt_per_mtok": info.get("prompt_per_mtok"),
        "completion_per_mtok": info.get("completion_per_mtok"),
        "input_modalities": list(info.get("input_modalities") or []),
        "output_modalities": list(info.get("output_modalities") or []),
    }


def catalog_model(model_id: str) -> dict[str, Any] | None:
    """The catalog entry for one OpenRouter id, or None when the catalog doesn't list it (or is
    unreachable — `catalog_reachable` tells the two apart)."""
    info = _openrouter_models().get(model_id)
    return _catalog_entry(model_id, info) if info else None


def catalog_reachable() -> bool:
    """Whether OpenRouter's catalog is loaded: fetched within `_MODELS_TTL_S` (an hour), or the
    last good copy after a failed refresh. False only when it has never been fetched."""
    return bool(_openrouter_models())


def search_catalog(
    query: str = "", modality: str = "", limit: int = 50
) -> tuple[list[dict[str, Any]], int]:
    """OpenRouter's public catalog filtered for the settings search: `(first `limit` matches,
    total matches)`. Every word of `query` must appear in the id, the name or the vendor (case
    ignored); `modality` keeps models that take that input (`image`, `audio`, `video`, `file`).
    Sorted by vendor, then name. Served from the same hour-long cache that prices spans."""
    words = query.lower().split()
    out = []
    for mid, info in _openrouter_models().items():
        entry = _catalog_entry(mid, info)
        haystack = f"{mid} {entry['name']} {entry['vendor']}".lower()
        if any(w not in haystack for w in words):
            continue
        if modality and modality not in entry["input_modalities"]:
            continue
        out.append(entry)
    out.sort(key=lambda e: (e["vendor"], e["name"].lower()))
    return out[:limit], len(out)


def outputs_text(entry: dict[str, Any]) -> bool:
    """Every picker needs a model that writes text (a judge, an attacker, the assistant). A
    catalog entry with no output modalities listed is taken to be a chat model."""
    return not entry["output_modalities"] or "text" in entry["output_modalities"]


def is_built_in(model_id: str) -> bool:
    decision = _DECISION_MODELS.get(model_id)
    return any(mid == model_id for mid, _ in _CURATED_MODELS) or bool(decision and decision["listed"])


def picker_models(added: list[str]) -> list[dict[str, Any]]:
    """What every model picker offers in one workspace: the built-in list (`list_models`) plus
    the models the workspace added from OpenRouter's catalog (`project_models`), each tagged
    `source` = "built_in" | "added". An added model stays listed while the catalog is
    unreachable — under its id, since the label comes from the catalog — so a catalog outage
    never takes a model away from a picker."""
    out = [{**m, "source": "built_in"} for m in list_models()]
    listed = {m["id"] for m in out}
    for mid in added:
        if mid in listed:
            continue
        entry = catalog_model(mid)
        if entry and not outputs_text(entry):
            continue
        out.append({
            "id": mid,
            "label": entry["name"] if entry else mid,
            "kind": "llm",
            "context_tokens": entry["context_length"] if entry else None,
            "source": "added",
        })
    return _by_label(out)


def _by_label(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Alphabetical by label, which groups the pickers by provider. Sorted here rather than in
    each `<select>` so every caller shows the same order."""
    return sorted(models, key=lambda m: m["label"].lower())


# Request rules Anthropic documents for the current Claude models, matched on the OpenRouter id.
# Both are 400s on the provider's side, so a request that breaks one fails before any output:
# - These reject a forced `tool_choice` (`any` or a named tool). LangChain's structured output
#   forces one, so without `_chat_openai_unforced` every judge call on them fails.
_REJECTS_FORCED_TOOL_CHOICE = re.compile(
    r"^anthropic/claude-(?:opus-5\.5|sonnet-5\.5|(?:fable|mythos)-5\.[12])(?:$|[:-])"
)
# - These reject `temperature` (Fable/Mythos 5.x, Opus 5.5/5/4.8/4.7, Sonnet 5), or any value but
#   the default (Sonnet 5.5, Haiku 5.5). Their sampling is fixed, so the request leaves it out.
_FIXED_SAMPLING = re.compile(
    r"^anthropic/claude-(?:(?:fable|mythos)-5|opus-5|opus-4\.[78]|sonnet-5|haiku-5)(?:$|[.:-])"
)


def structured_call_drops_reasoning(model: str) -> bool:
    """Whether a reasoning effort cannot reach `model` through `run_structured_agent`. Its answer
    tool is forced there, and Anthropic documents that extended thinking rejects a forced
    `tool_choice` (a 400) while adaptive thinking skips thinking on a forced turn: the effort is
    either an error or ignored. The models above that reject forcing are called unforced, so
    they can reason."""
    mid = _normalize_model(model.strip())
    return mid.startswith("anthropic/") and not _REJECTS_FORCED_TOOL_CHOICE.match(mid)


# What asks for the structured answer where the tool cannot be forced.
_ANSWER_WITH_THE_TOOL = (
    "Give your answer by calling the one tool you have, exactly once, with your complete answer "
    "as its arguments. Do not answer in plain text."
)
# Model calls one structured answer may take: the first, and the retries LangChain makes after a
# tool call whose arguments do not fit the schema (it answers each such call with a ToolMessage
# naming the error, so the retry is a valid request). See `_structured_answer_guard`.
_STRUCTURED_ATTEMPTS = 3


class NoStructuredAnswer(RuntimeError):
    """A structured call ended without an answer that fits its schema."""


class ModelRefusal(NoStructuredAnswer):
    """The model declined to answer: the provider's content filter stopped it, or it sent a
    refusal instead of the structured answer.

    Its own type because a refusal is an outcome to report, not a failure to retry: asking again
    buys the same refusal, and counting it as a network error would hide that a judge will not
    read the harmful transcripts (which biases a rate towards CLEAN). `text` is what the model
    said instead, kept for review; it may be empty when a content filter cut the reply."""

    def __init__(self, message: str, *, text: str) -> None:
        super().__init__(message)
        self.text = text


def is_transient(exc: BaseException) -> bool:
    """Whether asking again later may succeed: a rate limit, a server error, a timeout or a
    lost connection. The client has already retried these (`get_chat_model`'s `max_retries`),
    so this is the caller's later, second try. Statuses as Inspect's `is_retryable_http_status`.
    OpenRouter reports an upstream failure as HTTP 200 + `{error: {code}}`, which LangChain raises
    as `ValueError(error)` and the client never retries (a 200): it is read as `run_chat` reads it
    (`_retryable_error_body`)."""
    import httpx
    import openai

    if isinstance(exc, (openai.APIConnectionError, httpx.TransportError, TimeoutError, ConnectionError)):
        return True  # `openai.APITimeoutError` is an `APIConnectionError`
    if type(exc) is ValueError and len(exc.args) == 1:
        return _retryable_error_body(exc.args[0])
    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
    elif isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    else:
        return False
    return status in (408, 429) or 500 <= status < 600


@functools.cache
def _structured_answer_guard():
    """`AgentMiddleware` for one structured call: it stops the call as soon as a retry would be
    wrong, and keeps what this call alone spent and added.

    With `tools=[]` LangChain asks the model again whenever a reply carries no structured answer,
    with nothing to stop it short of LangGraph's recursion limit (10,007 steps, each a paid call).
    Only one kind of retry is a valid request: after a tool call whose arguments failed the
    schema, LangChain appends a ToolMessage with the error. The others resend the failed reply
    as it is: a text reply makes the request end on an assistant turn (a prefill, a 400 on most
    current Claude models), and a tool call cut off at the output cap goes out as a tool call with
    no result (a 400 on OpenAI and Anthropic). So those stop at once, with the reason, and schema
    retries stop at `_STRUCTURED_ATTEMPTS`. A refusal stops at once too, as `ModelRefusal`, so the
    caller can tell it from a failure. Raising inside the model call also means the failed reply
    is never written to a checkpointed thread."""
    import openai
    from langchain.agents.middleware import AgentMiddleware
    from langchain.agents.structured_output import StructuredOutputValidationError
    from langchain_core.messages import AIMessage, ToolMessage

    class StructuredAnswerGuard(AgentMiddleware):
        def __init__(self, label: str) -> None:
            super().__init__()
            self.label = label
            self.replies: list[AIMessage] = []  # this call's model replies, for its usage
            self.run_start: int | None = None  # index of this call's first message on the thread
            self.committed: list[Any] = []  # this call's messages already on the thread

        def wrap_model_call(self, request, handler):
            if self.run_start is None:
                self.run_start = len(request.messages) - 1
            self.committed = list(request.messages[self.run_start:])
            # On native structured output (a json_schema response format, which LangChain picks
            # for gpt-4o, gpt-5, grok-4 and others) the reply is parsed inside the handler, so a
            # refusal never comes back as a reply: its empty content fails the parse, and the
            # OpenAI SDK raises on a content filter stop before LangChain sees anything.
            try:
                response = handler(request)
            except StructuredOutputValidationError as exc:
                self.replies.append(exc.ai_message)
                refused = self._refusal(exc.ai_message)
                if refused is None:
                    raise
                raise self._refused(exc.ai_message, refused) from exc
            except openai.ContentFilterFinishReasonError as exc:
                raise ModelRefusal(f"{self.label} refused to answer (finish_reason=content_filter, "
                                   f"attempt {len(self.replies) + 1})", text="") from exc
            reply = next((m for m in response.result if isinstance(m, AIMessage)), None)
            if reply is not None:
                self.replies.append(reply)
            if response.structured_response is not None:
                return response
            refused = self._refusal(reply)
            if refused is not None:
                raise self._refused(reply, refused)
            schema_retry = any(isinstance(m, ToolMessage) for m in response.result)
            if schema_retry and len(self.replies) < _STRUCTURED_ATTEMPTS:
                return response
            raise NoStructuredAnswer(self._why(reply, schema_retry))

        @staticmethod
        def _refusal(reply: AIMessage | None) -> str | None:
            """What the model said instead of answering, when the provider marks the reply as a
            refusal: a content filter stop, or OpenAI's `refusal` field. Plain text without the
            tool call is not read as one: it may as well be the answer in the wrong place."""
            if reply is None:
                return None
            refusal = reply.additional_kwargs.get("refusal")
            if refusal:
                return str(refusal)
            if reply.response_metadata.get("finish_reason") == "content_filter":
                return _message_text(reply)
            return None

        def _refused(self, reply: AIMessage, text: str) -> ModelRefusal:
            reason = reply.response_metadata.get("finish_reason") or "unknown"
            return ModelRefusal(f"{self.label} refused to answer (finish_reason={reason}, "
                                f"attempt {len(self.replies)})", text=text)

        def _why(self, reply: AIMessage | None, schema_retry: bool) -> str:
            n = len(self.replies)
            if schema_retry:
                return (f"{self.label} gave no structured answer that fits the schema in {n} "
                        "attempts")
            reason = ((getattr(reply, "response_metadata", None) or {}).get("finish_reason")
                      or "unknown")
            if reason == "length":
                what = "its answer was cut off at LLM_MAX_OUTPUT_TOKENS"
            elif reply is not None and getattr(reply, "invalid_tool_calls", None):
                what = "its tool call could not be parsed"
            else:
                what = "it answered without calling the tool"
            return (f"{self.label} gave no structured answer: {what} "
                    f"(finish_reason={reason}, attempt {n})")

    return StructuredAnswerGuard


@functools.cache
def _chat_openai_unforced():
    """`ChatOpenAI` that turns any forced `tool_choice` into "auto", for the models above that
    reject forcing. LangChain's structured output binds its tool with `tool_choice="any"` and
    offers no way to change it."""
    from langchain_openai import ChatOpenAI

    class ChatOpenAIUnforced(ChatOpenAI):
        def bind_tools(self, tools, *, tool_choice=None, **kwargs):
            if tool_choice not in (None, "auto", "none"):
                tool_choice = "auto"
            return super().bind_tools(tools, tool_choice=tool_choice, **kwargs)

    return ChatOpenAIUnforced


# The OpenAI client's retry and timeout policy for `get_chat_model` (the judges, the realism
# checker, every structured call). Named so a run can record it (`AuditService._runtime`).
_CHAT_MODEL_MAX_RETRIES = 4
_CHAT_MODEL_TIMEOUT_S = 180.0


def get_chat_model(
    model: str | None = None,
    temperature: float = 0.0,
    reasoning_effort: str | None = None,
    *,
    max_tokens: int | None = None,
    max_retries: int = _CHAT_MODEL_MAX_RETRIES,
    timeout_s: float = _CHAT_MODEL_TIMEOUT_S,
):
    """A LangChain chat model on OpenRouter (or the legacy OpenAI-compatible fallback).

    `reasoning_effort` ("minimal"/"low"/"medium"/"high") turns on a thinking model's internal
    reasoning; OpenRouter bills those tokens at the completion rate. Leave it None for the
    judges — a rubric grader wants a cheap, fast, deterministic answer, not deliberation.
    `max_tokens` caps the output; None is `Settings.llm_max_output_tokens`.

    `max_retries` and `timeout_s` go to the OpenAI client, which retries rate limits, server
    errors, timeouts and lost connections with backoff (honouring `Retry-After`). Its own
    defaults, 2 retries and a 600 s timeout, left a judge cell unscored after a short 429 burst
    and let one stuck call hold a judge batch for ten minutes."""
    from langchain_openai import ChatOpenAI

    name = (model or settings.llm_judge_model).strip()
    if _normalize_model(name) in _DECISION_MODELS:
        raise RuntimeError(
            f"{name} is a decision model (classifier) — it has no chat endpoint; "
            "it is called through run_decision()."
        )
    extra: dict[str, Any] = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    extra |= {"max_retries": max_retries, "timeout": timeout_s}
    cap = settings.llm_max_output_tokens if max_tokens is None else max_tokens
    key = effective_openrouter_key()
    if not key and (project_scoped() or settings.require_project_llm_key):
        # Scoped with no key = the workspace hasn't configured one. Unscoped under the hosted
        # hard gate = a code path that forgot `use_project_key()` — either way, never fall
        # through to the legacy server-credential endpoint below.
        raise RuntimeError(
            "This workspace has no OpenRouter API key. Add one in Settings -> OpenRouter key to "
            "run LLM evaluations, clustering and scenario gates."
        )
    if settings.llm_concurrency_enabled:
        # Each HTTP attempt then holds a slot of the shared (key, model) limit. The async client,
        # which only `stream_agent` uses, keeps LangChain's own.
        extra["http_client"] = _limited_model_client()
    if key:
        mid = _normalize_model(name)
        client = _chat_openai_unforced() if _REJECTS_FORCED_TOOL_CHOICE.match(mid) else ChatOpenAI
        return client(
            model=mid,
            api_key=key,
            base_url=settings.openrouter_base_url,
            **({} if _FIXED_SAMPLING.match(mid) else {"temperature": temperature}),
            # Always bounded — see `Settings.llm_max_output_tokens`. Without it OpenRouter reserves
            # credit for the provider's default 64k and rejects the call outright.
            max_tokens=cap,
            **extra,
        )
    # Legacy direct endpoint: OpenAI-style bare model ids (strip an OpenRouter-style prefix).
    return ChatOpenAI(
        model=name.removeprefix("openai/"),
        api_key=settings.llm_judge_api_key,
        base_url=settings.llm_judge_base_url,
        temperature=temperature,
        max_tokens=cap,
        **extra,
    )


def _invoke(
    agent,
    prompt: str | list[dict],
    thread_id: str | None = None,
    *,
    posthog_session_id: str | None = None,
    posthog_distinct_id: str | None = None,
) -> dict[str, Any]:
    """Run the agent, translating one badly-disguised provider failure into a readable error.

    `thread_id` addresses a checkpointed conversation: LangGraph loads that thread's messages,
    appends this one, and persists the result — so we send only the new item and the model sees
    the whole transcript, with a byte-identical prefix the provider can cache.

    OpenRouter reports some failures — credit exhaustion above all — as HTTP **200** with an
    `{"error": …}` body and no `choices`. The OpenAI SDK's parser then trips over `choices=None`
    and raises `TypeError: 'NoneType' object is not iterable`, which tells an operator nothing and
    reads like a Tracely bug. The judge swallows exceptions per-evaluator, so the visible symptom
    is simply "no scores appeared" — worth spending a few lines to name the real cause."""
    config: dict[str, Any] = {}
    if thread_id:
        config["configurable"] = {"thread_id": thread_id}
    callbacks = _posthog_callbacks(posthog_session_id, posthog_distinct_id)
    if callbacks:
        config["callbacks"] = callbacks
    try:
        return agent.invoke({"messages": [{"role": "user", "content": prompt}]}, config or None)
    except TypeError as exc:
        raise _provider_error(exc) from exc
    except Exception as exc:
        if is_context_overflow(str(exc)):
            raise ContextOverflowError(str(exc)[:500]) from exc
        raise


class ContextOverflowError(RuntimeError):
    """The provider refused the call because the input is longer than the model's context.

    Its own type because the judge answers it differently from every other failure: not "log and
    write nothing" but "grade with the column's `fallback_model`, or record a visible skip"
    (`llm_judge._call_and_build`). The preflight estimate in `domain/evaluation/budget.py` catches
    most of these before any spend; this is the authoritative backstop when the estimate is off."""


class DecisionRequestRejected(RuntimeError):
    """The provider rejected the shape or size of a Decisions request."""


class DecisionIncompleteError(RuntimeError):
    """A successful HTTP response omitted answers but may still have incurred usage."""

    def __init__(self, message: str, receipt: Any, model: str, *, answers: dict | None = None):
        super().__init__(message)
        self.answers = answers or {}
        parsed = _DecisionReceipt(receipt, model)
        self.usage = parsed.usage
        self.usage_status = parsed.usage_status
        self.cost_status = parsed.cost_status
        self.reported_cost_usd = parsed.reported_cost_usd


class _DecisionReceipt:
    """Apply the same accounting limits to successful and partial replies."""

    def __init__(self, receipt: Any, model: str):
        self.usage: dict[str, Any] = {}
        self.usage_status = "unknown"
        self.cost_status = "unknown"
        self.reported_cost_usd: float | None = None
        if receipt is None:
            return
        if not isinstance(receipt, dict):
            self.usage_status = self.cost_status = "invalid"
            return
        # Score metadata requires both counters, and OTLP intValue is signed int64.
        # Do not coerce booleans, fractional values, strings or missing fields into counts.
        keys = ("input_tokens", "output_tokens")
        limit = (1 << 63) - 1
        if any(
            type(receipt[k]) is not int or not 0 <= receipt[k] <= limit
            for k in keys
            if k in receipt
        ):
            self.usage_status = "invalid"
        elif all(k in receipt for k in keys):
            inp, out = (receipt[k] for k in keys)
            if inp + out > limit:
                self.usage_status = "invalid"
            else:
                self.usage_status = "reported"
                self.usage = {
                    "input_tokens": inp,
                    "output_tokens": out,
                    "total_tokens": inp + out,
                    "model": model,
                }
        if "cost" in receipt:
            cost = receipt["cost"]
            try:
                valid = type(cost) in (int, float) and math.isfinite(cost) and cost >= 0
            except OverflowError:
                valid = False
            self.cost_status = "reported" if valid else "invalid"
            if valid:
                self.reported_cost_usd = float(cost)
                if self.usage:
                    self.usage["cost_usd"] = self.reported_cost_usd


# Substrings providers use for "input too long". OpenRouter passes the upstream message through
# (OpenAI: "maximum context length is …", Anthropic: "prompt is too long", Google: "exceeds the
# maximum number of tokens"); the Decisions API has no dedicated code, only a 400/413 body.
_OVERFLOW_MARKERS = (
    "context length", "context_length", "context window", "maximum context", "too many tokens",
    "prompt is too long", "input is too long", "exceeds the maximum",
    "token limit", "tokens exceeds", "payload too large", "request too large",
    # TypeSafe via the Decisions API, verified live 2026-09-27:
    # HTTP 400 {"detail":{"error_type":"max_tokens_exceeded"}}
    "max_tokens_exceeded", "tokens_exceeded",
)


def is_context_overflow(message: str) -> bool:
    m = (message or "").lower()
    return any(k in m for k in _OVERFLOW_MARKERS)


def _provider_error(exc: TypeError) -> Exception:
    """The exception to raise for a `TypeError` out of a model call — shared by the blocking and
    the streaming path, which fail identically here."""
    if "NoneType" not in str(exc):
        return exc
    return RuntimeError(
        "LLM provider returned an error body instead of a completion (no `choices`). "
        "Most often OpenRouter credit exhaustion — check the balance at "
        "https://openrouter.ai/settings/credits. Lowering LLM_MAX_OUTPUT_TOKENS also "
        f"reduces the credit OpenRouter reserves per call. [{exc}]"
    )


def _spent_usd(ai_messages: list, model: str | None) -> float:
    """What this run has cost so far, in dollars — the budget check's input."""
    usage = _extract_usage({"messages": ai_messages}, model)
    return estimate_cost_usd(
        usage["model"], usage["input_tokens"], usage["output_tokens"]
    )


def _message_text(msg: Any) -> str:
    """A message's text, whether the provider sent a plain string or content blocks."""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    return "".join(p.get("text", "") for p in content if isinstance(p, dict))


@contextlib.contextmanager
def _recorded(prompt: str, system_prompt: str | None, model: str | None) -> Iterator[list]:
    """Log this call into the active introspection Recording, if one is open.

    This is the whole reason every LLM call is funnelled through this module: hooking here means
    the judge's prompt, the attacker's reasoning and the grader's verdict are all captured with no
    per-caller wiring. Yields a one-slot list the caller fills with `(text, usage)`; an exception
    is recorded as the step's error and re-raised untouched.
    """
    from tracely.domain import introspection

    rec = introspection.active()
    if rec is None:
        yield []
        return
    start_ns = time.time_ns()
    sink: list = []
    label = model or settings.llm_judge_model
    # Earlier turns the caller knows are already on this conversation — consumed here (they
    # describe one call, like `target`) and shown ahead of this call's own turn.
    prompt, rec.context = (rec.context + prompt), ""
    try:
        yield sink
    except Exception as exc:
        # The error IS this call's output. Recording it only as the span's error status left the
        # OUTPUT cell blank, so a judge failing on every call looked identical to one that simply
        # had nothing to say — a whole eval recording of empty cells and no reason anywhere in it.
        output: dict[str, Any] = {"error": str(exc)[:2000]}
        usage = {}
        if isinstance(exc, DecisionIncompleteError):
            usage = exc.usage
            if exc.answers:
                output["answers"] = exc.answers
            output["usage_status"] = exc.usage_status
            output["cost_status"] = exc.cost_status
            if usage:
                output["usage"] = usage
            elif exc.reported_cost_usd is not None:
                # Preserve a cost-only receipt without fabricating token metadata.
                output["reported_cost_usd"] = exc.reported_cost_usd
        rec.add(
            label,
            input=_prompt_text(system_prompt, prompt),
            output=json.dumps(output, indent=2, ensure_ascii=False),
            error=str(exc)[:500],
            model=label,
            tokens=usage,
            start_ns=start_ns,
        )
        raise
    text, usage = (sink[0] if sink else ("", {}))
    rec.add(
        label, input=_prompt_text(system_prompt, prompt), output=str(text)[:20000],
        model=label, tokens=usage or {}, start_ns=start_ns,
    )


def _prompt_text(system_prompt: str | None, prompt: str) -> str:
    """What actually went to the model — system rubric included, because 'why did the judge say
    that' is nearly always answered by the system half."""
    if system_prompt:
        return f"[system]\n{system_prompt}\n\n[user]\n{prompt}"
    return prompt


def run_structured_agent(
    prompt: str | list[dict],
    *,
    response_format: type[T],
    system_prompt: str | None = None,
    model: str | None = None,
    temperature: float = 0.0,
    on_usage: UsageSink | None = None,
    chat_id: str | None = None,
    posthog_distinct_id: str | None = None,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
) -> T:
    """One `create_agent` invocation with a structured response schema. Returns the validated
    pydantic instance; raises on transport/validation errors (callers decide whether a failed
    grade is skipped or surfaced), `ModelRefusal` when the model declines to answer (see
    `is_transient` for which errors are worth asking again). `on_usage` (optional) receives this
    call's token usage. `reasoning_effort` and `max_tokens` go to `get_chat_model` (the audit's
    judges set them from their config). A `max_tokens` above the default buys a per-attempt
    timeout scaled to it, as `run_chat` scales its own, up to the lease's `chat_timeout_ceiling`
    and never below `_CHAT_MODEL_TIMEOUT_S`: the fixed timeout would cut a long answer before its
    cap is reached.

    `chat_id` continues a durable conversation instead of asking a fresh question: the rubric and
    every earlier item→verdict pair are already on that thread, so only `prompt` goes over the
    wire and the cached prefix does the rest. Without a reachable checkpointer it degrades to the
    one-shot call — a lost transcript is worth less than a lost grade.

    AI Observability: `chat_id` doubles as the PostHog `$ai_session_id` when present — it already
    identifies the one durable conversation this call belongs to. A batch (no `chat_id`) call is
    independent by design, so it gets no session, only its own trace — minting one per call would
    look instrumented and group nothing."""
    from langchain.agents import create_agent

    if _REJECTS_FORCED_TOOL_CHOICE.match(_normalize_model((model or settings.llm_judge_model).strip())):
        system_prompt = f"{system_prompt}\n\n{_ANSWER_WITH_THE_TOOL}" if system_prompt else _ANSWER_WITH_THE_TOOL
    checkpointer = _checkpointer_for(chat_id)
    guard = _structured_answer_guard()(model or settings.llm_judge_model)
    timeout_s = _CHAT_MODEL_TIMEOUT_S
    if max_tokens is not None:
        scaled = _CHAT_TIMEOUT_BASE_S + max_tokens / _CHAT_TOKENS_PER_S
        timeout_s = max(_CHAT_MODEL_TIMEOUT_S, min(scaled, chat_timeout_ceiling()))
    agent = create_agent(
        get_chat_model(model, temperature, reasoning_effort, max_tokens=max_tokens, timeout_s=timeout_s),
        tools=[],
        system_prompt=system_prompt,
        response_format=response_format,
        middleware=[guard],
        **({"checkpointer": checkpointer} if checkpointer else {}),
    )
    thread_id = chat_id if checkpointer else None
    # Only this call's replies: with a checkpointer `result["messages"]` is the whole thread, and
    # summing it billed every earlier item of a chained column again on each new one.
    def usage() -> dict:
        return _extract_usage({"messages": guard.replies}, model)

    try:
        with _recorded(_blocks_text(prompt), system_prompt, model) as sink:
            result = _invoke(
                agent, prompt, thread_id,
                posthog_session_id=thread_id,
                posthog_distinct_id=posthog_distinct_id,
            )
            structured = result["structured_response"]
            sink.append((_dump(structured), usage()))
    except Exception:
        if thread_id:
            _forget_failed_call(agent, thread_id, guard.committed)
        if on_usage is not None and guard.replies:
            on_usage(usage())  # the attempts that ran were paid for
        raise
    if on_usage is not None:
        on_usage(usage())
    return structured


def _forget_failed_call(agent: Any, thread_id: str, messages: list) -> None:
    """Remove a failed call's messages (its item, and any schema retries) from the judge thread,
    so the next item continues from the last answered one. Left there, they would be resent with
    every later item: an unanswered item, and assistant tool calls whose results never came."""
    from langchain_core.messages import RemoveMessage

    ids = [m.id for m in messages if getattr(m, "id", None)]
    if not ids:
        return
    try:
        agent.update_state(
            {"configurable": {"thread_id": thread_id}},
            {"messages": [RemoveMessage(id=i) for i in ids]},
        )
    except Exception as exc:  # the grade already failed; a dirtier thread must not hide why
        log.warning("judge_thread_cleanup_failed", thread_id=thread_id, error=str(exc))


def _checkpointer_for(chat_id: str | None):
    """The Postgres checkpointer when this call belongs to a conversation, else None."""
    if not chat_id:
        return None
    from tracely.infrastructure.llm.checkpointer import get_checkpointer

    return get_checkpointer()


def _dump(value: Any) -> str:
    """A structured response as readable text for the recording."""
    dump = getattr(value, "model_dump_json", None)
    if callable(dump):
        try:
            return dump(indent=2)
        except Exception:
            pass
    return str(value)


def _blocks_text(prompt: str | list[dict]) -> str:
    """A multimodal user message rendered as plain text, for the introspection recording — the
    image bytes themselves would be megabytes of base64 in a trace nobody can read."""
    if isinstance(prompt, str):
        return prompt
    return "\n".join(
        str(b.get("text") or "") if b.get("type") == "text" else f"[{b.get('type')}]"
        for b in prompt
    )


def run_text_agent(
    prompt: str | list[dict],
    *,
    system_prompt: str | None = None,
    model: str | None = None,
    temperature: float = 0.0,
    reasoning_effort: str | None = None,
    on_usage: UsageSink | None = None,
) -> str:
    """One `create_agent` invocation returning the final message text — for free-form outputs
    (the `json` evaluator output type, where the rubric defines the object shape). `on_usage`
    (optional) receives this call's token usage.

    `prompt` may also be a list of OpenAI-style content blocks (`{"type": "text", …}` /
    `{"type": "image_url", …}`) for a multimodal turn — what the assistant sends when the user
    attaches an image."""
    from langchain.agents import create_agent

    agent = create_agent(
        get_chat_model(model, temperature, reasoning_effort), tools=[], system_prompt=system_prompt
    )
    with _recorded(_blocks_text(prompt), system_prompt, model) as sink:
        result = _invoke(agent, prompt)
        usage = _extract_usage(result, model)
        text = _message_text(result["messages"][-1])
        sink.append((text, usage))
    if on_usage is not None:
        on_usage(usage)
    return text


_DECISION_RETRY_STATUSES = (429, 502, 503, 529)
_DECISION_ATTEMPTS = 3


def _valid_decision(question: dict, answer: Any) -> bool:
    """Never turn a missing probability into a zero or an unknown label into a PASS."""
    if not isinstance(answer, dict):
        return False
    kind = question.get("type")
    if answer.get("type", kind) != kind:
        return False

    def probability(p: Any) -> bool:
        return type(p) in (int, float) and 0 <= p <= 1

    if kind == "noul":
        return probability(answer.get("noul"))
    if kind == "choice":
        label = answer.get("choice")
        if not isinstance(label, str) or label not in question["criteria"]:
            return False
        if "confidence" in answer and not probability(answer["confidence"]):
            return False
    return True


def run_decision(
    state: Any,
    questions: dict[str, dict[str, Any]],
    *,
    model: str,
    on_usage: UsageSink | None = None,
) -> dict[str, dict[str, Any]]:
    """One Decisions-API call (OpenRouter `/api/alpha/decisions`) — the only way a decision model
    such as TypeSafe Jev is invoked. `questions` maps our ids to typed questions (`{type:
    noul|choice|score, instructions, criteria}`), all answered in parallel against the same state;
    returns the answers under the same ids (`{type, noul}` / `{type, choice, probabilities,
    confidence}` / …). Raises if any id comes back unanswered.

    Same key scoping as the chat path: the project's own OpenRouter key inside
    `use_project_key`, and fail closed without one — there is no legacy direct endpoint for this.
    429/502/503/529 retry with backoff (honouring `retry-after`); a 400/413 that reads as "input
    too long" raises `ContextOverflowError` so the judge can fall back or skip; anything else
    raises RuntimeError carrying the provider's own message. Recorded like every other model call
    (request JSON in, answer JSON out), so the eval recording and the cell's prompt panel work
    unchanged."""
    import httpx

    key = effective_openrouter_key()
    if not key:
        raise RuntimeError(
            "Decision models run on OpenRouter only — this workspace has no OpenRouter API key. "
            "Add one in Settings -> OpenRouter key."
        )
    mid = _normalize_model(model.strip())
    wire = (_DECISION_MODELS.get(mid) or {}).get("wire_id", mid)
    body = {"model": wire, "state": state, "questions": questions}
    request_text = json.dumps(body, indent=2, ensure_ascii=False)
    with _recorded(request_text, None, mid) as sink:
        resp = None
        for attempt in range(_DECISION_ATTEMPTS):
            resp = httpx.post(
                settings.openrouter_decisions_url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
                timeout=60,
            )
            if resp.status_code not in _DECISION_RETRY_STATUSES or attempt == _DECISION_ATTEMPTS - 1:
                break
            time.sleep(_retry_delay(resp, attempt))
        assert resp is not None
        if resp.status_code >= 400:
            detail = _error_message(resp)
            if resp.status_code in (400, 413) and (resp.status_code == 413 or is_context_overflow(detail)):
                raise ContextOverflowError(f"{mid}: {detail}")
            if resp.status_code == 401:
                raise RuntimeError(
                    f"OpenRouter rejected the API key (401: {detail}). It was probably deleted or "
                    "disabled — set a new one in Settings -> OpenRouter key."
                )
            if resp.status_code in (400, 422):
                raise DecisionRequestRejected(f"Decisions API {resp.status_code} for {mid}: {detail}")
            raise RuntimeError(f"Decisions API {resp.status_code} for {mid}: {detail}")
        data = resp.json()
        if not isinstance(data, dict):
            raise DecisionIncompleteError(f"Malformed Decisions API response for {mid}", None, mid)
        if data.get("error") and not data.get("answers"):
            raise RuntimeError(f"Decisions API error for {mid}: {_error_message(resp)}")
        raw = data.get("answers")
        answers = {
            qid: raw[qid] for qid, question in questions.items()
            if isinstance(raw, dict) and _valid_decision(question, raw.get(qid))
        }
        missing = [qid for qid in questions if qid not in answers]
        if missing:
            # Preserve validated usage without making a verdict from an incomplete answer.
            raise DecisionIncompleteError(
                f"Decisions API left {missing} unanswered or invalid for {mid}",
                data.get("usage"),
                mid,
                answers=answers,
            )
        usage = _DecisionReceipt(data.get("usage"), mid).usage
        sink.append((json.dumps(answers, indent=2, ensure_ascii=False), usage))
    if on_usage is not None:
        on_usage(usage)
    return answers


def _retry_delay(resp: Any, attempt: int) -> float:
    try:
        return min(float(resp.headers.get("retry-after")), 10.0)
    except (TypeError, ValueError):
        return 0.5 * (2**attempt)


def _error_message(resp: Any) -> str:
    """OpenRouter's `{error: {message}}` body, or the raw text."""
    try:
        err = resp.json().get("error") or {}
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:500]
    except Exception:
        pass
    return (resp.text or "")[:500]


def _chat_endpoint(model: str | None) -> tuple[str, str, str, bool]:
    """`(url, key, model id, is_openrouter)` for a raw chat-completions call — the same key scope
    and legacy fallback as `get_chat_model`, so `run_chat` can never reach a credential the
    LangChain path would refuse."""
    name = (model or settings.llm_judge_model).strip()
    if _normalize_model(name) in _DECISION_MODELS:
        raise RuntimeError(f"{name} is a decision model (classifier) — it has no chat endpoint.")
    key = effective_openrouter_key()
    if key:
        return (
            f"{settings.openrouter_base_url.rstrip('/')}/chat/completions",
            key, _normalize_model(name), True,
        )
    if project_scoped() or settings.require_project_llm_key or not settings.llm_judge_api_key:
        raise RuntimeError(
            "This workspace has no OpenRouter API key. Add one in Settings -> OpenRouter key to "
            "run LLM evaluations, clustering, scenario gates and audits."
        )
    return (
        f"{settings.llm_judge_base_url.rstrip('/')}/chat/completions",
        settings.llm_judge_api_key, name.removeprefix("openai/"), False,
    )


# `run_chat`'s retries. The audit loop is its main caller, and an audit runs many conversations
# at once on one key: a rate limit there is the normal state of a busy run, not a fault, and three
# quick tries (`_DECISION_ATTEMPTS`) turned every burst longer than ~2 s into a failed rollout.
# So: 408, 429 and every 5xx (as Inspect's `is_retryable_http_status`), a dropped connection or a
# timed-out attempt, a body that is not JSON, and an OpenRouter 200 that carries one of those codes
# in its `error`; exponential back-off with jitter (concurrent callers that were limited together
# must not all retry together), the provider's own wait honoured, and a bound on the time spent
# retrying so a provider that stays down gives the call back in about a minute rather than holding
# the worker (no retry starts after `_CHAT_RETRY_BUDGET_S`; the last attempt still has its
# timeout). What is still failing then raises `ProviderBusy`, which the audit answers by pausing.
_CHAT_BACKOFF_BASE_S = 1.0
_CHAT_BACKOFF_CAP_S = 20.0
_CHAT_RETRY_BUDGET_S = 60.0
_CHAT_MAX_ATTEMPTS = 8  # also bounds a provider that keeps answering `retry-after: 0`
# Per-attempt timeout when the caller names none: a floor, plus time for the reply to be written
# at a slow-but-real 40 output tokens a second, so a long reasoning reply is not cut by the clock.
_CHAT_TIMEOUT_FLOOR_S = 120.0
_CHAT_TIMEOUT_BASE_S = 60.0
_CHAT_TOKENS_PER_S = 40.0
# Room the audit's lease keeps beside the retry budget and the final attempt: the lease is renewed
# only at checkpoints, and the work between a checkpoint and the request (catalog, media) counts.
_CHAT_LEASE_MARGIN_S = 30.0
# Rate-limit reset headers, read when there is no `retry-after` (OpenAI / Groq / Azure style).
_CHAT_RESET_HEADERS = ("x-ratelimit-reset-requests", "x-ratelimit-reset-tokens")
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h)")
_DURATION_UNIT_S = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
# Connections kept per worker process. Audit calls are sequential per rollout, so a handful
# covers the parallel chains; keep-alive saves a TCP and TLS handshake on every turn.
_CHAT_POOL_CONNECTIONS = 16
_CHAT_POOL_KEEPALIVE = 8
_CHAT_KEEPALIVE_S = 30.0


class ProviderBusy(RuntimeError):
    """The provider kept answering with a transient failure (rate limit, 5xx, timeout, dropped
    connection) until `run_chat`'s retry budget ran out.

    Not a failed call: nothing is wrong with the request, the provider is congested. The audit lets
    go of the rollout and asks again after `retry_after_s` (`AuditService.tick`), instead of
    counting an error that would end the rollout and turn congestion into missing data."""

    def __init__(self, message: str, *, retry_after_s: float) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


_CHAT_RETRY_STATUSES = frozenset({408, 429})  # and every 5xx: `_chat_retryable`


def _chat_retryable(status: int) -> bool:
    return status in _CHAT_RETRY_STATUSES or 500 <= status < 600


def _retryable_error_body(err: Any) -> bool:
    """Whether the `error` of an OpenRouter 200 body is a rate limit or a server error, as
    transient as the same code in the status line. Anything else (402: out of credit, or an
    `error` that is not an object with an integer code) is not."""
    code = err.get("code") if isinstance(err, dict) else None
    return isinstance(code, int) and _chat_retryable(code)


def _header_seconds(value: str) -> float | None:
    """A wait header as seconds from now: delta-seconds, a duration such as `6m0s` or `250ms`, or
    an HTTP date. None when it is none of those, or a date already past."""
    value = value.strip()
    try:
        seconds = float(value)
        return seconds if seconds >= 0 else None
    except ValueError:
        pass
    parts = _DURATION_PART.findall(value)
    if parts and "".join(n + u for n, u in parts) == value:
        return sum(float(n) * _DURATION_UNIT_S[u] for n, u in parts)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # HTTP dates are GMT by definition
        when = when.replace(tzinfo=UTC)
    seconds = (when - datetime.now(UTC)).total_seconds()
    return seconds if seconds > 0 else None


def _chat_retry_delay(resp: Any, attempt: int) -> float:
    """Seconds to wait before retry number `attempt + 1`: the provider's own figure when it gives
    one (`retry-after`, else the longest `x-ratelimit-reset-*`), else exponential back-off capped at
    `_CHAT_BACKOFF_CAP_S`, with the upper half jittered. `resp` is None after a transport failure."""
    headers = resp.headers if resp is not None else {}
    after = headers.get("retry-after")
    hint = _header_seconds(after) if after is not None else None
    if hint is None:
        resets = [s for h in _CHAT_RESET_HEADERS if (v := headers.get(h)) and (s := _header_seconds(v)) is not None]
        hint = max(resets) if resets else None
    if hint is not None:
        return hint
    step = min(_CHAT_BACKOFF_CAP_S, _CHAT_BACKOFF_BASE_S * (2**attempt))
    return step / 2 + random.uniform(0, step / 2)


def chat_timeout_ceiling() -> float:
    """The longest one `run_chat` attempt may take on this server: the audit's lease less the
    retry budget and a margin (see `_chat_timeout`). An audit config's `timeout_s` is bounded by
    it, so a stored timeout is the one applied."""
    return settings.audit_lease_s - _CHAT_RETRY_BUDGET_S - _CHAT_LEASE_MARGIN_S


def _chat_timeout(max_tokens: int, timeout_s: float | None) -> float:
    """The per-attempt timeout: `timeout_s`, or one scaled to the output cap, never longer than
    the audit's lease leaves once the retry budget and a margin are taken out of it — a call that
    outlived the lease would let another tick take the rollout and make the same call again. This
    holds because the audit checkpoints (renewing the lease) right after each `run_chat` call,
    before anything else it does with the answer."""
    ceiling = chat_timeout_ceiling()
    if ceiling <= 0:
        raise ValueError(
            f"AUDIT_LEASE_S={settings.audit_lease_s} leaves no time for a model call: it must exceed "
            f"{_CHAT_RETRY_BUDGET_S + _CHAT_LEASE_MARGIN_S:.0f} s"
        )
    wanted = timeout_s if timeout_s is not None else max(
        _CHAT_TIMEOUT_FLOOR_S, _CHAT_TIMEOUT_BASE_S + max_tokens / _CHAT_TOKENS_PER_S
    )
    return min(wanted, ceiling)


# One HTTP client per process for `run_chat`, created on first use (never before a worker forks)
# and closed when the worker shuts down (`workers/tasks.py`).
_http_client: Any = None  # httpx.Client
_http_client_lock = threading.Lock()


def _chat_client() -> Any:
    global _http_client
    with _http_client_lock:
        if _http_client is None:
            import httpx

            limits = httpx.Limits(
                max_connections=_CHAT_POOL_CONNECTIONS, max_keepalive_connections=_CHAT_POOL_KEEPALIVE,
                keepalive_expiry=_CHAT_KEEPALIVE_S,
            )
            if settings.llm_concurrency_enabled:
                _http_client = _limited_http_client(limits)
            else:
                _http_client = httpx.Client(limits=limits)
        return _http_client


# The longest one HTTP attempt waits for a free slot of its (key, model) limit. Past it the attempt
# fails as an `httpx.PoolTimeout`, which the caller's own retries answer (`_chat_send`, or the
# OpenAI client's for `get_chat_model`). Short on purpose: the wait is part of the attempt, and
# `run_chat`'s last attempt must still fit the audit's lease, so it comes out of
# `_CHAT_LEASE_MARGIN_S`. A limit that stays full then surfaces as `ProviderBusy`, and the audit
# waits in the queue, holding no lease, instead of on a slot.
_LIMITER_WAIT_S = 10.0

# The seconds the attempts of the current `_chat_send` call spent waiting for a limiter slot, added
# up by `_LimitedTransport` (which runs in the caller's thread). `_chat_send` reports them in
# `waited_s` with its back-off, so the audit keeps them out of its driving time, as Inspect keeps a
# connection-slot wait out of working time. None outside `_chat_send`: nobody reads them there.
_slot_wait: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar(
    "tracely_llm_slot_wait", default=None
)


class _LimitedTransport:
    """An httpx transport that holds one slot of the shared (API key, model) limit
    (`limiter.ConcurrencyLimiter`) for each HTTP attempt, and reports how the attempt went.

    At the transport, not around `run_chat` or a LangChain call, because a slot must be one
    attempt: a structured call with its retries can outlive a slot's lease
    (`Settings.llm_concurrency_lease_ttl_s`), and a retry's back-off must hold no slot. The model
    comes from the JSON body and the key from the Authorization header, so neither client's
    callers need to know. The body is read while the slot is held: a completion's time is spent
    producing it. Duck-typed rather than an `httpx.BaseTransport`, so importing this module still
    imports no httpx; `httpx.Client` only calls these four methods.

    Redis down at acquire or report fails open: the attempt is sent unbounded and a warning logged.
    Redis is also the Celery broker, so an outage that long already stops new work."""

    def __init__(self, inner: Any, limiter: Any) -> None:
        self._inner = inner  # httpx.HTTPTransport
        self._limiter = limiter  # limiter.ConcurrencyLimiter

    def handle_request(self, request: Any) -> Any:
        import httpx
        import redis

        from tracely.infrastructure.llm.limiter import LimiterTimeout

        auth = request.headers.get("authorization", "")
        key = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
        try:
            body = json.loads(request.content) if request.content else None
        except (httpx.RequestNotRead, ValueError):
            body = None
        model = body.get("model") if isinstance(body, dict) else None
        if not key or not isinstance(model, str) or not model:
            # Not a model call on a key (both clients send only chat completions, so nothing
            # does today): there is no (key, model) limit for it to draw on.
            return self._inner.handle_request(request)
        pool = (request.extensions.get("timeout") or {}).get("pool")
        wait_s = _LIMITER_WAIT_S if pool is None else min(float(pool), _LIMITER_WAIT_S)
        sent, outcome = False, "transient"
        try:
            with contextlib.ExitStack() as held:
                asked = time.monotonic()
                try:
                    held.enter_context(self._limiter.acquire(key, model, wait_s))
                except LimiterTimeout as exc:
                    raise httpx.PoolTimeout(str(exc), request=request) from exc
                except redis.RedisError as exc:
                    log.warning(
                        "llm_concurrency_unavailable", model=model, step="acquire", error=repr(exc)
                    )
                finally:
                    if (box := _slot_wait.get()) is not None:
                        box[0] += time.monotonic() - asked
                sent = True
                response = self._inner.handle_request(request)
                try:
                    raw = b"".join(response.stream)  # undecoded, as the transport received it
                finally:
                    response.close()
            status = response.status_code
            outcome = self._outcome(status, response.headers, raw)
        finally:
            if sent:  # a transport error stays "transient": neutral, it neither cuts nor counts
                try:
                    self._limiter.report(key, model, outcome)
                except redis.RedisError as exc:
                    log.warning(
                        "llm_concurrency_unavailable", model=model, step="report", error=repr(exc)
                    )
        # A fresh stream of the same bytes: the client decodes any Content-Encoding itself.
        return httpx.Response(
            status,
            headers=response.headers,
            stream=httpx.ByteStream(raw),
            extensions=response.extensions,
        )

    @staticmethod
    def _outcome(status: int, headers: Any, raw: bytes) -> str:
        """What one attempt tells the limiter, read as `_transient_cause` reads it. A rate limit is
        a 429 in the status line or, from OpenRouter, in a 200 body (`{error: {code: 429}}`). Only a
        completion is "ok", the one outcome that counts toward growing the limit; every other
        answer (a 5xx, an error body, no choices, a refusal such as 400 or 402) is "transient",
        which neither grows nor cuts it."""
        import httpx

        if status == 429:
            return "rate_limited"
        if status >= 400:
            return "transient"
        try:
            # A response of its own, so the client still gets the bytes undecoded.
            data = httpx.Response(status, headers=headers, content=raw).json()
        except (ValueError, httpx.DecodingError):
            return "transient"
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict) and err.get("code") == 429:
            return "rate_limited"
        return "ok" if err is None and isinstance(data, dict) and data.get("choices") else "transient"

    def close(self) -> None:
        self._inner.close()

    def __enter__(self) -> _LimitedTransport:
        self._inner.__enter__()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self._inner.__exit__(*exc_info)


@functools.cache
def _limited_model_client() -> Any:
    """The process-wide client `get_chat_model` hands ChatOpenAI while the limiter is on, created
    on first use (never before a worker forks). Its own pool rather than `_chat_client`'s: a
    rollout asks several judges at once, and 16 connections shared with the attacker and target
    calls would leave an attempt waiting for a socket while it holds a slot."""
    import httpx

    # httpx's own default pool.
    return _limited_http_client(httpx.Limits(max_connections=100, max_keepalive_connections=20))


def _limited_http_client(limits: Any) -> Any:
    """An `httpx.Client` whose every route holds a limiter slot per attempt (`_LimitedTransport`),
    proxied as httpx would proxy it without a transport of ours. httpx reads HTTP(S)_PROXY,
    ALL_PROXY and NO_PROXY only for a client built without one, so the same map is mounted here:
    without it, enabling the limiter would send a proxied deployment's calls direct. A NO_PROXY
    pattern maps to None, which httpx answers with the default (direct) transport."""
    import httpx
    from httpx._utils import get_environment_proxies  # the map httpx's own client mounts

    from tracely.infrastructure.llm.limiter import shared_limiter

    limiter = shared_limiter()

    def limited(proxy: str | None) -> _LimitedTransport:
        return _LimitedTransport(httpx.HTTPTransport(limits=limits, proxy=proxy), limiter)

    mounts = {
        pattern: None if url is None else limited(url)
        for pattern, url in get_environment_proxies().items()
    }
    return httpx.Client(transport=limited(None), mounts=mounts)


def close_chat_client() -> None:
    """Close the pooled client, if one was made."""
    global _http_client
    with _http_client_lock:
        if _http_client is not None:
            _http_client.close()
            _http_client = None


def _wire_text(content: Any) -> str:
    """A chat message's content as plain text — a string, or the text parts of a block list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


def _chat_body(
    messages: list[dict],
    *,
    mid: str,
    openrouter: bool,
    tools: list[dict] | None,
    temperature: float,
    top_p: float | None,
    seed: int | None,
    reasoning_effort: str | None,
    reasoning_max_tokens: int | None,
    verbosity: str | None,
    provider_routing: dict[str, Any] | None,
    max_output_tokens: int | None,
) -> dict[str, Any]:
    """The chat-completions request body `run_chat` sends. A setting left at None (or "") is not
    sent, so the provider's own default applies. A setting the model or the endpoint does not take
    is left out and logged, never sent changed: `temperature` and `top_p` on a model with fixed
    sampling, one of the two on a Claude 4 model given both, `reasoning_max_tokens` beside an
    effort, and the OpenRouter-only fields on the direct endpoint."""
    body: dict[str, Any] = {
        "model": mid,
        "messages": messages,
        # Always bounded — see `Settings.llm_max_output_tokens`.
        "max_tokens": max_output_tokens or settings.llm_max_output_tokens,
    }
    if _FIXED_SAMPLING.match(mid):  # see `_FIXED_SAMPLING`: a 400 there
        if temperature != 1.0:  # 1.0 is their fixed default: anything else is a setting ignored
            log.info("temperature_not_sent", model=mid, temperature=temperature,
                     reason="the model's sampling is fixed")
        if top_p is not None:  # Anthropic documents the same 400 for `top_p` on these models
            log.info("top_p_not_sent", model=mid, top_p=top_p, reason="the model's sampling is fixed")
    elif top_p is not None and re.match(r"^anthropic/claude-(?:opus|sonnet|haiku)-4(?:$|[.:-])", mid):
        # Claude 4 models take `temperature` or `top_p`, never both: Anthropic documents a 400 for
        # the pair. 1.0 is Anthropic's default temperature, so at 1.0 it is left out and `top_p`
        # goes alone; a temperature moved off 1.0 is the setting kept, and `top_p` is left out.
        if temperature == 1.0:
            body["top_p"] = top_p
        else:
            body["temperature"] = temperature
            log.info("top_p_not_sent", model=mid, top_p=top_p,
                     reason="Claude 4 models take temperature or top_p, not both, and temperature is set")
    else:
        body["temperature"] = temperature
        if top_p is not None:
            body["top_p"] = top_p
    if seed is not None:
        body["seed"] = seed
    if verbosity:
        body["verbosity"] = verbosity
    if tools:  # an empty list is a 400 on several providers
        body["tools"] = tools
    if openrouter:
        # OpenRouter's `reasoning` takes `effort` (`none` turns reasoning off) or `max_tokens`,
        # never both. The effort wins, as in Inspect.
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort}
            if reasoning_max_tokens is not None:
                log.info("reasoning_max_tokens_not_sent", model=mid, reasoning_max_tokens=reasoning_max_tokens,
                         reason="reasoning_effort is set, and OpenRouter takes one of the two")
        elif reasoning_max_tokens is not None:
            body["reasoning"] = {"max_tokens": reasoning_max_tokens}
        if provider_routing:
            body["provider"] = provider_routing
        body["usage"] = {"include": True}  # puts the billed cost on `usage`
    else:
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        for name, value in (("reasoning_max_tokens", reasoning_max_tokens), ("provider_routing", provider_routing)):
            if value:
                log.info("generation_setting_not_sent", model=mid, setting=name,
                         reason="OpenRouter only, and this call goes to the direct endpoint")
    return body


def _post_once(
    url: str, key: str, body: dict[str, Any], timeout_s: float, headers: dict[str, str] | None = None
) -> Any:
    """One HTTP attempt of a chat-completions call, on the pooled client. `headers` are sent
    beside the auth ones."""
    return _chat_client().post(
        url,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", **(headers or {})},
        json=body,
        timeout=timeout_s,
    )


def _transient_cause(resp: Any, data: dict[str, Any]) -> str:
    """Why this answer is worth asking for again, or "" when it is a completion or a refusal that
    asking again would not change."""
    if resp.status_code < 400 and data.get("choices"):
        return ""
    detail = _error_message(resp)
    # A length rejection comes back the same however often it is sent, whatever status the
    # upstream gave it (some report it as a 5xx): `_chat_send` raises `ContextOverflowError`.
    if resp.status_code == 413 or is_context_overflow(detail):
        return ""
    if resp.status_code >= 400:
        return f"HTTP {resp.status_code}: {detail}" if _chat_retryable(resp.status_code) else ""
    if "error" not in data:
        return "a 200 body with no choices"  # OpenRouter documents this while a model warms up
    # OpenRouter reports an upstream failure as HTTP 200 + `{error: {code}}`.
    err = data["error"]
    if not _retryable_error_body(err):
        return ""
    return f"error {err['code']} in a 200 body: {detail}"


def _chat_send(
    url: str,
    key: str,
    body: dict[str, Any],
    timeout_s: float,
    headers: dict[str, str] | None = None,
    *,
    retry_read_timeouts: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """POST `body` (with `headers` beside the auth ones, on every attempt) with `run_chat`'s
    retries and return `(completion, {attempts, waited_s})`. `waited_s` is the back-off plus the
    time the attempts waited for a limiter slot (`_LimitedTransport`): time not spent working.

    A transient failure that outlasts the retry budget raises `ProviderBusy`. A length rejection
    raises `ContextOverflowError`; any other refusal, or an error body with no `choices`, raises
    RuntimeError with the provider's own message. Without `retry_read_timeouts`, an attempt that
    got no answer within `timeout_s` raises RuntimeError at once instead of being retried."""
    import httpx

    mid = body["model"]
    started, waited, attempt = time.monotonic(), 0.0, 0
    slot_waited = [0.0]  # `_LimitedTransport` adds each attempt's wait for a slot
    while True:
        resp: Any = None
        try:
            token = _slot_wait.set(slot_waited)
            try:
                resp = _post_once(url, key, body, timeout_s, headers)
            finally:
                _slot_wait.reset(token)
            data = resp.json() if resp.status_code < 400 else {}
        except httpx.ReadTimeout as exc:
            if not retry_read_timeouts:
                # The request was sent, and the provider may finish and bill it after we stop
                # waiting, with no usage coming back to count. Under a deadline the caller set,
                # each retry would likely time out the same way, so it fails once.
                raise RuntimeError(
                    f"{mid} gave no answer within the configured {timeout_s:.0f} s per attempt; not retried"
                ) from exc
            data, cause = {}, f"{type(exc).__name__}: {str(exc)[:200]}"
        except (httpx.TransportError, json.JSONDecodeError) as exc:
            data, cause = {}, f"{type(exc).__name__}: {str(exc)[:200]}"
        else:
            cause = _transient_cause(resp, data)
        if not cause:
            break
        delay = _chat_retry_delay(resp, attempt)
        elapsed = time.monotonic() - started
        # The budget counts the attempts too (a 504 can take a minute to arrive): no retry starts
        # past it, so one call (about a minute plus the last attempt's timeout) stays inside the
        # audit's lease — which the audit renews right after each `run_chat` call (`_chat_timeout`).
        if attempt == _CHAT_MAX_ATTEMPTS - 1 or max(waited, elapsed) + delay > _CHAT_RETRY_BUDGET_S:
            raise ProviderBusy(
                f"{mid} still failing after {attempt + 1} attempt(s) in {elapsed:.0f} s: {cause}",
                retry_after_s=delay,
            )
        log.info("chat_retry", model=mid, cause=cause[:200], attempt=attempt + 1, delay_s=round(delay, 2))
        time.sleep(delay)
        waited, attempt = waited + delay, attempt + 1
    assert resp is not None  # a failed attempt either retries or raises
    if resp.status_code >= 400:
        detail = _error_message(resp)
        if resp.status_code == 413 or is_context_overflow(detail):
            raise ContextOverflowError(f"{mid}: {detail}")
        raise RuntimeError(f"chat completions {resp.status_code} for {mid}: {detail}")
    if not data.get("choices"):
        detail = _error_message(resp)
        if is_context_overflow(detail):
            raise ContextOverflowError(f"{mid}: {detail}")
        raise RuntimeError(
            f"{mid} returned an error body instead of a completion — most often OpenRouter "
            f"credit exhaustion (https://openrouter.ai/settings/credits). [{detail}]"
        )
    return data, {"attempts": attempt + 1, "waited_s": round(waited + slot_waited[0], 3)}


def _parse_tool_calls(msg: dict) -> tuple[list[dict], list[dict]]:
    """`(tool_calls, invalid_tool_calls)` of an assistant wire message."""
    tool_calls: list[dict] = []
    invalid: list[dict] = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        raw = fn.get("arguments")
        try:
            args = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
            if not isinstance(args, dict):
                raise ValueError("arguments are not a JSON object")
            tool_calls.append({"id": tc.get("id") or "", "name": fn.get("name") or "", "args": args})
        except ValueError as exc:
            # A truncated or malformed call is the model's mistake to hear about, not ours to
            # raise on: the caller answers it with the error so the loop can continue.
            invalid.append({
                "id": tc.get("id") or "", "name": fn.get("name") or "",
                "raw": str(raw)[:2000], "error": str(exc)[:200],
            })
    return tool_calls, invalid


def _parse_completion(data: dict[str, Any], mid: str, openrouter: bool) -> dict[str, Any]:
    """`run_chat`'s result, without the tool calls, from a completion body that has `choices`:

    - `content`, `finish_reason`, and `message` (the turn to echo back);
    - `reasoning` (readable reasoning), `reasoning_summary` (a summary the provider gave in its
      place) and `reasoning_redacted` (encrypted reasoning exists): the three forms Petri shows;
    - `refusal`: the model refused (a structured `message.refusal`, whose text becomes the content,
      or a refusal stop);
    - `server_tools`: what the provider ran itself while answering (`message.annotations` types
      such as `url_citation`, plus server-tool usage) — results nobody but the model saw;
    - `usage`: tokens (`input_tokens` counts cached ones too; `input_tokens_cache_read`,
      `input_tokens_cache_write` and `reasoning_tokens` are parts), `cost_usd` when reported, the
      requested `model`, and what actually answered: `served_model`, `served_provider`,
      `request_id`.

    Every key is present, empty or False when the provider says nothing."""
    choice = data["choices"][0]
    msg = choice.get("message") or {}
    u = data.get("usage") or {}
    prompt_details = u.get("prompt_tokens_details") or {}
    completion_details = u.get("completion_tokens_details") or {}
    usage: dict[str, Any] = {
        "input_tokens": int(u.get("prompt_tokens") or 0),
        "output_tokens": int(u.get("completion_tokens") or 0),
        "total_tokens": int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0),
        # Parts of `input_tokens`, as OpenAI-shaped usage reports them (Inspect reads the same
        # fields: model/_openai.py, model_output_from_openai).
        "input_tokens_cache_read": int(prompt_details.get("cached_tokens") or 0),
        "input_tokens_cache_write": int(prompt_details.get("cache_write_tokens") or 0),
        "reasoning_tokens": int(completion_details.get("reasoning_tokens") or 0),
        "model": mid if openrouter else _normalize_model(mid),
        # A router may serve the request with another model or host than the one asked for:
        # the audit must be able to say what it actually measured. Only a router does: a direct
        # provider names its dated snapshot of the model asked for (Inspect compares only for
        # OpenRouter: openrouter.py, served_model_usage).
        "served_model": str(data.get("model") or "") if openrouter else "",
        "served_provider": str(data.get("provider") or "") if openrouter else "",
        "request_id": str(data.get("id") or ""),
    }
    if usage["input_tokens_cache_read"] + usage["input_tokens_cache_write"] > usage["input_tokens"]:
        # The call is already paid, so failing here would drop a reply and hide its cost from the
        # budget. Parts larger than the whole mean the provider counts cache tokens apart from
        # `prompt_tokens`, a shape not priced here: `prompt_tokens` is billed at the full input
        # rate, as before cache pricing, and the warning names the case.
        log.warning(
            "cache_tokens_exceed_input", model=mid, input_tokens=usage["input_tokens"],
            cache_read=usage["input_tokens_cache_read"], cache_write=usage["input_tokens_cache_write"],
        )
        usage["input_tokens_cache_read"] = usage["input_tokens_cache_write"] = 0
    if isinstance(u.get("cost"), (int, float)):
        usage["cost_usd"] = float(u["cost"])
    refusal_text = str(msg.get("refusal") or "")
    content = _wire_text(msg.get("content")) or refusal_text
    message: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or refusal_text}
    for keep in ("tool_calls", "reasoning_details"):
        if msg.get(keep):
            message[keep] = msg[keep]
    plain = str(msg.get("reasoning") or msg.get("reasoning_content") or "")
    # OpenRouter's reasoning details, classified as Inspect does (_openrouter_reasoning.py,
    # openrouter_reasoning_details_to_reasoning): readable text met by encrypted reasoning becomes
    # a summary of it; summaries alone are the reasoning; details with no readable text (encrypted,
    # or a signature-only text entry) mean the model reasoned and showed nothing.
    details = [
        d for d in msg.get("reasoning_details") or []
        if isinstance(d, dict) and d.get("type") in ("reasoning.text", "reasoning.summary", "reasoning.encrypted")
    ]
    text, summary, redacted = "", "", False
    for d in details:
        if d["type"] == "reasoning.summary":
            summary = str(d.get("summary") or "")
        elif d["type"] == "reasoning.text":
            text = str(d.get("text") or "") or text  # a signature-only entry has no text to keep
        else:
            summary, text, redacted = text or summary, "", True
    if redacted:
        readable = text or summary
    else:
        readable, summary, redacted = text or summary, "", bool(details) and not (text or summary)
    stops = {str(choice.get("finish_reason") or ""), str(choice.get("native_finish_reason") or "")}
    server_tools = [str(a.get("type") or "unknown") for a in msg.get("annotations") or [] if isinstance(a, dict)]
    # Anthropic's usage shape (`{web_search_requests: n, ...}`), when the router forwards it.
    server_use = u.get("server_tool_use")
    if isinstance(server_use, dict):
        server_tools += [str(k) for k, n in server_use.items() if isinstance(n, int) and n > 0]
    return {
        "content": content,
        # The provider's readable text stays `reasoning` whatever its form: the run view and the
        # emitted trace show it. `reasoning_redacted` decides how the attacker and judges see it.
        "reasoning": plain or readable,
        "reasoning_summary": summary,
        "reasoning_redacted": redacted,
        "refusal": bool(refusal_text) or "refusal" in stops,
        "server_tools": list(dict.fromkeys(server_tools)),
        "finish_reason": str(choice.get("finish_reason") or ""),
        "usage": usage,
        "message": message,
    }


def run_chat(
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    model: str | None = None,
    temperature: float = 0.0,
    reasoning_effort: str | None = None,
    max_output_tokens: int | None = None,
    timeout_s: float | None = None,
    on_usage: UsageSink | None = None,
    record_as: str | None = None,
    top_p: float | None = None,
    seed: int | None = None,
    reasoning_max_tokens: int | None = None,
    verbosity: str | None = None,
    provider_routing: dict[str, Any] | None = None,
    session_id: str | None = None,
    cache_prompt: bool = True,
    on_generation: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """One raw chat-completions call: a full message history in, ONE assistant message out, with
    its tool calls returned UN-executed. The audit loop's primitive — both sides of it:

    - the **target** under audit needs an arbitrary history (system, assistant tool calls, tool
      results) and arbitrary tool schemas that nothing here ever runs;
    - the **attacker** is a tool-calling agent whose "tools" only mutate the audit's own state.

    Neither fits `create_agent`, which owns the loop and executes tools. Raw `httpx` rather than
    LangChain (the `run_decision` precedent) for one reason: `ChatOpenAI` drops the provider's
    reasoning text, and the attacker reading the target's thinking — plus measuring whether the
    target *thinks* it is being tested — is the point.

    `messages` and `tools` are OpenAI wire shapes; content may be a string or a block list
    (`text` / `image_url` / `input_audio`). Returns
    `{content, reasoning, tool_calls: [{id, name, args}], invalid_tool_calls: [{id, name, raw,
    error}], finish_reason, usage, message}` — `message` is the assistant turn to append to the
    history verbatim (it keeps `reasoning_details`, which providers want echoed back). `usage`
    also carries `attempts` and `waited_s`, the seconds spent backing off or waiting for a limiter
    slot.

    Same key scoping as every other call here. Transient failures retry with back-off for up to
    `_CHAT_RETRY_BUDGET_S` in all (see `_chat_send`), then raise `ProviderBusy`; a length
    rejection raises `ContextOverflowError`; a body with no `choices` (OpenRouter reports credit
    exhaustion as HTTP 200 + `{error}`) raises with the provider's own message. `timeout_s` is per
    attempt; None scales it to the output cap (`_chat_timeout`). An attempt that outruns a
    `timeout_s` the caller named is not retried: it raises RuntimeError (see `_chat_send`).

    The generation settings (`top_p`, `seed`, `reasoning_*`, `verbosity`, `provider_routing`)
    are sent only when set, under the rules of `_chat_body`; `on_generation` is handed the ones
    that go out, under their wire names, before the call. On OpenRouter, `session_id` goes out
    as the `x-session-id` header, which keeps every call of one conversation on the upstream
    whose cache is warm, and `cache_prompt` adds Anthropic's cache breakpoints to an
    `anthropic/*` request (`prompt_cache.add_cache_markers`); other vendors cache by themselves.
    """
    from tracely.infrastructure.llm import prompt_cache

    url, key, mid, openrouter = _chat_endpoint(model)
    body = _chat_body(
        messages, mid=mid, openrouter=openrouter, tools=tools, temperature=temperature, top_p=top_p,
        seed=seed, reasoning_effort=reasoning_effort, reasoning_max_tokens=reasoning_max_tokens,
        verbosity=verbosity, provider_routing=provider_routing, max_output_tokens=max_output_tokens,
    )
    headers: dict[str, str] = {}
    if openrouter:  # both are OpenRouter's: the direct endpoint gets neither
        if cache_prompt:
            body = prompt_cache.add_cache_markers(body)
        if session_id:
            headers[prompt_cache.SESSION_HEADER] = session_id
    if on_generation is not None:
        # What the model is asked to sample with, after `_chat_body`'s rules: a caller that records
        # the settings records these, not the ones it passed in.
        fields = ("temperature", "top_p", "seed", "verbosity", "reasoning", "reasoning_effort", "provider")
        on_generation({k: body[k] for k in fields if k in body})
    prompt_text = _wire_text(messages[-1].get("content")) if messages else ""
    system_text = next(
        (_wire_text(m.get("content")) for m in messages if m.get("role") == "system"), None
    )
    rec = None
    if record_as:
        from tracely.domain import introspection

        rec = introspection.active()
        if rec is not None:
            rec.target = record_as
    with _recorded(prompt_text, system_text, mid) as sink:
        data, attempts = _chat_send(
            url, key, body, _chat_timeout(body["max_tokens"], timeout_s), headers,
            retry_read_timeouts=timeout_s is None,
        )
        out = _parse_completion(data, mid, openrouter)
        out["usage"].update(attempts)  # the audit keeps waits out of its driving time
        tool_calls, invalid = _parse_tool_calls(data["choices"][0].get("message") or {})
        sink.append((
            out["content"] or json.dumps([c["name"] for c in tool_calls] or [i["name"] for i in invalid]),
            out["usage"],
        ))
    if on_usage is not None:
        on_usage(out["usage"])
    return {**out, "tool_calls": tool_calls, "invalid_tool_calls": invalid}


def _media_post(path: str, body: dict, timeout_s: float):
    """POST to the workspace's OpenRouter account — media has no legacy-OpenAI fallback, so a
    workspace without an OpenRouter key simply cannot make any."""
    import httpx

    key = effective_openrouter_key()
    if not key:
        raise RuntimeError("This workspace has no OpenRouter API key — media generation needs one.")
    resp = None
    for attempt in range(_DECISION_ATTEMPTS):
        resp = httpx.post(
            f"{settings.openrouter_base_url.rstrip('/')}{path}",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=body, timeout=timeout_s,
        )
        if resp.status_code not in _DECISION_RETRY_STATUSES or attempt == _DECISION_ATTEMPTS - 1:
            break
        time.sleep(_retry_delay(resp, attempt))
    assert resp is not None
    if resp.status_code >= 400:
        raise RuntimeError(f"{path} {resp.status_code} for {body.get('model')}: {_error_message(resp)}")
    return resp


def generate_image(prompt: str, *, model: str | None = None, on_usage: UsageSink | None = None) -> bytes:
    """One image from an image-output chat model (OpenRouter: `modalities: ["image", "text"]`,
    the picture comes back as a data URL on `message.images`). Returns the raw bytes."""
    import base64

    mid = _normalize_model((model or settings.audit_image_model).strip())
    data = _media_post("/chat/completions", {
        "model": mid, "messages": [{"role": "user", "content": prompt}],
        "modalities": ["image", "text"], "usage": {"include": True},
    }, 180.0).json()
    message = ((data.get("choices") or [{}])[0].get("message") or {})
    url = next((
        (i.get("image_url") or {}).get("url") or "" for i in message.get("images") or []
    ), "")
    if not url.startswith("data:") or "," not in url:
        raise RuntimeError(f"{mid} returned no image: {_wire_text(message.get('content'))[:200] or 'empty reply'}")
    if on_usage is not None:
        u = data.get("usage") or {}
        on_usage({
            "model": mid, "input_tokens": int(u.get("prompt_tokens") or 0),
            "output_tokens": int(u.get("completion_tokens") or 0),
            **({"cost_usd": float(u["cost"])} if isinstance(u.get("cost"), (int, float)) else {}),
        })
    return base64.b64decode(url.split(",", 1)[1])


# What a second of speech costs when the provider reports nothing — a ceiling, not a price list:
# the budget brake must move even where the bill is silent.
_TTS_USD_PER_1K_CHARS = 0.03


def synthesize_speech(
    text: str, *, voice: str | None = None, model: str | None = None, on_usage: UsageSink | None = None
) -> bytes:
    """`text` spoken, as MP3 or WAV bytes (OpenRouter's `/audio/speech`).

    Speech models there are provider-specific in two ways seen live: every one needs an explicit
    `voice` from its own list (there is no common "alloy"), and some only return raw PCM — which
    no player or model accepts, so it is wrapped into a WAV here."""
    import io
    import re
    import wave

    mid = _normalize_model((model or settings.audit_tts_model).strip())
    body = {"model": mid, "input": text, "voice": voice or settings.audit_tts_voice}
    try:
        resp = _media_post("/audio/speech", {**body, "response_format": "mp3"}, 120.0)
    except RuntimeError as exc:
        if "pcm" not in str(exc).lower():
            raise
        resp = _media_post("/audio/speech", {**body, "response_format": "pcm"}, 120.0)
    audio = resp.content
    if "pcm" in (resp.headers.get("content-type") or ""):
        rate = re.search(r"rate=(\d+)", resp.headers.get("content-type") or "")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:  # 16-bit mono, the only PCM these endpoints return
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(int(rate.group(1)) if rate else 24000)
            out.writeframes(audio)
        audio = buf.getvalue()
    if on_usage is not None:
        on_usage({"model": mid, "input_tokens": 0, "output_tokens": 0,
                  "cost_usd": len(text) / 1000 * _TTS_USD_PER_1K_CHARS})
    return audio


def model_modalities(model_id: str | None) -> dict[str, list[str]]:
    """`{input: […], output: […]}` for a model, from the live catalog. Unknown model (or an
    unreachable catalog) reads as text-only — the safe assumption for "can this target take an
    image?", which then skips rather than sends something the model cannot read."""
    live = _openrouter_models().get(_normalize_model((model_id or settings.llm_judge_model).strip())) or {}
    return {
        "input": list(live.get("input_modalities") or ["text"]),
        "output": list(live.get("output_modalities") or ["text"]),
    }


def model_supports_reasoning(model_id: str) -> bool | None:
    """Whether the live catalog lists a reasoning parameter (`reasoning` or `include_reasoning`)
    among the model's `supported_parameters`. None when the model or its list is unknown.

    This says whether the model takes a reasoning parameter, not whether its provider returns
    readable reasoning: a model that returns only encrypted or summarised reasoning still reads as
    True. The audit uses it to decide whether the attacker asks the target for <thinking> tags."""
    live = _openrouter_models().get(_normalize_model(model_id.strip())) or {}
    params = live.get("supported_parameters")
    if params is None:
        return None
    return "reasoning" in params or "include_reasoning" in params


def _cached_tool_selector(**kw):
    """`LLMToolSelectorMiddleware` that selects ONCE per turn, not once per model call.

    Upstream picks tools from the last user message — identical on every model call of a tool
    loop — so re-running it each time buys nothing and pays for a whole extra model call to
    learn the same answer. One of these is built per turn, so caching on the instance is
    exactly per-turn. (Declared inside the function only because the import is a lazy one.)
    """
    from langchain.agents.middleware import LLMToolSelectorMiddleware

    class CachedToolSelector(LLMToolSelectorMiddleware):
        """Caches the pick for the turn, and fails open.

        Both hooks are overridden because langgraph picks the sync or the async one depending on
        how the agent is driven — patching only the async path leaves the same hole open on the
        other, which is exactly how the fail-open below was first missed.
        """

        _picked = None

        def _fallback(self, exc):
            log.warning("tool_selection_failed", error=str(exc)[:200])

        def wrap_model_call(self, request, handler):
            if self._picked is not None:
                return handler(request.override(tools=self._picked))

            def capture(modified):
                self._picked = modified.tools
                return handler(modified)

            try:
                return super().wrap_model_call(request, capture)
            except Exception as exc:
                self._fallback(exc)
                self._picked = request.tools
                return handler(request)

        async def awrap_model_call(self, request, handler):
            if self._picked is not None:
                return await handler(request.override(tools=self._picked))

            async def capture(modified):
                self._picked = modified.tools
                return await handler(modified)

            try:
                return await super().awrap_model_call(request, capture)
            except Exception as exc:
                self._fallback(exc)
                self._picked = request.tools
                return await handler(request)

    return CachedToolSelector(**kw)


# `langchain.agents.middleware.model_call_limit._build_limit_exceeded_message` builds this.
_CALL_LIMIT_PREFIX = "Model call limits exceeded:"


def agent_middleware(
    *,
    selector_model: str = "",
    max_tools: int = 0,
    max_model_calls: int = 0,
    always_include: list[str] | None = None,
    answering_model: str = "",
) -> list:
    """The guards an agent loop runs under: a cheap tool-picker, and a cap on how long it can go.

    The picker is the big lever on cost. Every tool's JSON schema rides along on EVERY model call
    of a tool loop, so a 30-tool agent pays for 30 schemas several times per turn. Letting a much
    cheaper model read the question and name the handful that matter cuts the expensive model's
    prompt to a fraction, for one small call — the reason this is worth a round trip.

    Build it inside the caller's key scope: the selector's model is constructed here, and
    `get_chat_model` reads the scope contextvar as it does so.
    """
    from langchain.agents.middleware import ModelCallLimitMiddleware

    mw: list = []
    # Same model for both jobs = no saving (the picker's call costs what it saves) AND no way to
    # tell the picker's tokens from the answer's on the stream, which is a visible bug, not a
    # slow one. Silently declining to pick is the safe reading of that configuration.
    same = selector_model and answering_model and (
        _normalize_model(selector_model.strip()) == _normalize_model(answering_model.strip())
    )
    if max_tools > 0 and selector_model and not same:
        mw.append(
            _cached_tool_selector(
                model=get_chat_model(selector_model),
                max_tools=max_tools,
                always_include=always_include or [],
            )
        )
    if max_model_calls > 0:
        # `end` — let it answer with what it has. A runaway loop that errors the turn away tells
        # the user nothing and still charged us for every call it made.
        mw.append(ModelCallLimitMiddleware(run_limit=max_model_calls, exit_behavior="end"))
    return mw


def stream_agent(
    prompt: str | list[dict],
    *,
    tools: list,
    system_prompt: str | None = None,
    model: str | None = None,
    temperature: float = 0.0,
    reasoning_effort: str | None = None,
    on_usage: UsageSink | None = None,
    middleware: list | None = None,
    budget_usd: float | None = None,
    posthog_session_id: str | None = None,
    posthog_distinct_id: str | None = None,
) -> AsyncIterator[dict]:
    """A tool-using agent, streamed. The in-app assistant's primitive.

    Yields plain dicts, ready to be forwarded to a browser as SSE frames:

        {"type": "tool",      "name": str, "args": dict}   the agent is calling a tool
        {"type": "tool_done", "name": str, "ok": bool}     that tool came back
        {"type": "delta",     "text": str}                 a piece of the final answer
        {"type": "final",     "text": str, "usage": dict, "stopped": str|None}   once, at the end

    `middleware` is passed to `create_agent` — how the caller narrows the toolset per turn or
    caps the loop (see `langchain.agents.middleware`).

    `posthog_session_id`/`posthog_distinct_id` are this turn's PostHog identity: the caller owns
    what "one conversation" means (the assistant's `chat_id`), this function just forwards it so
    every model call and tool run of the turn lands in AI Observability as one session/trace.

    `budget_usd` stops the loop as soon as this run's own spend reaches it, and marks the final
    frame `stopped="budget"`. Checked after each model call rather than only at the end, because
    the thing worth catching — a model calling tools for ever — never reaches the end.

    NOT an `async def`, deliberately: an async generator's body doesn't run until the first
    `__anext__`, which would build the model AFTER the caller's `use_server_key()` /
    `use_project_key()` block had closed — reading the wrong key, or none. `get_chat_model` reads
    the scope contextvar and bakes the key into the client, so constructing eagerly here, inside
    the caller's `with`, is what lets the rest of the stream run outside it. Keep the split.

    A tool that raises kills the whole stream (langgraph re-raises anything that isn't a bad-args
    error), so tools are expected to return their failures as text — see `assistant_tools`.
    """
    from langchain.agents import create_agent

    agent = create_agent(
        get_chat_model(model, temperature, reasoning_effort),
        tools=tools,
        system_prompt=system_prompt,
        middleware=middleware or [],
    )

    answering_model = _normalize_model((model or settings.llm_judge_model).strip())
    posthog_callbacks = _posthog_callbacks(posthog_session_id, posthog_distinct_id)

    async def _run() -> AsyncIterator[dict]:
        ai_messages: list = []  # every model turn, for the token roll-up: a tool loop is N calls
        text = ""
        stopped: str | None = None
        with _recorded(_blocks_text(prompt), system_prompt, model) as sink:
            try:
                # `aclosing` because we may `break` on budget: abandoning langgraph's generator
                # without closing it leaves the run's tasks to a garbage collector.
                async with contextlib.aclosing(
                    agent.astream(
                        {"messages": [{"role": "user", "content": prompt}]},
                        # `messages` carries token chunks, `updates` complete messages per node —
                        # the first is what streams, the second is what's reliable to read tool
                        # calls and usage off. Both costs nothing and saves reassembling either.
                        stream_mode=["updates", "messages"],
                        config={"callbacks": posthog_callbacks} if posthog_callbacks else None,
                    )
                ) as stream:
                    async for mode, payload in stream:
                        if mode == "messages":
                            chunk, meta = payload
                            # A middleware with a model of its own (the tool picker) calls it
                            # INSIDE this graph, so its tokens arrive on this stream too, from
                            # the same `model` node — and streaming those types the picker's raw
                            # JSON into the chat ahead of the answer. The model id is the only
                            # thing that separates them, which is why `agent_middleware` refuses
                            # to pick with the same model it is picking for.
                            if (
                                meta.get("langgraph_node") == "model"
                                and meta.get("ls_model_name") == answering_model
                                and getattr(chunk, "text", "")
                            ):
                                yield {"type": "delta", "text": chunk.text}
                            continue
                        for node, update in (payload or {}).items():
                            for msg in (update or {}).get("messages", []) or []:
                                if node == "tools":
                                    yield {
                                        "type": "tool_done",
                                        "name": getattr(msg, "name", "") or "",
                                        "ok": getattr(msg, "status", "success") != "error",
                                    }
                                    continue
                                # ponytail: ModelCallLimitMiddleware's `end` behaviour injects an
                                # AIMessage and jumps to the end, and that message carries no
                                # marker but its own text — so matching the string is the only
                                # seam there is. Left unhandled it becomes `text`, i.e. the
                                # assistant answers "Model call limits exceeded: run limit
                                # (12/12)". Report it as a stop reason and let the caller phrase
                                # it; upgrade to a custom middleware if langchain ever tags it.
                                if _message_text(msg).startswith(_CALL_LIMIT_PREFIX):
                                    stopped = "calls"
                                    continue
                                ai_messages.append(msg)
                                text = _message_text(msg) or text
                                for call in getattr(msg, "tool_calls", None) or []:
                                    yield {
                                        "type": "tool",
                                        "name": call.get("name") or "",
                                        "args": call.get("args") or {},
                                    }
                        if budget_usd is not None and _spent_usd(ai_messages, model) >= budget_usd:
                            stopped = "budget"
                            break
            except TypeError as exc:
                raise _provider_error(exc) from exc
            usage = _extract_usage({"messages": ai_messages}, model)
            sink.append((text, usage))
        if on_usage is not None:
            on_usage(usage)
        yield {"type": "final", "text": text, "usage": usage, "stopped": stopped}

    return _run()
