"""A bound on in-flight model calls per (API key, model), shared by every worker, with a limit
that adapts to the provider's rate limits.

Every rollout, judge and column that calls the same model on the same key draws on one provider
quota, so the bound must be global, not per process: the slots live in Redis. Each held slot is a
lease in a sorted set scored by its expiry, so a worker that dies holding one frees it after
`lease_ttl_s` without anyone cleaning up. The set is keyed by `sha256(api_key)[:12]:model` — the
raw key never reaches Redis.

The limit itself is adaptive, after Inspect AI's `AdaptiveConcurrencyController` (inspect_ai
0.3.288, `util/_concurrency.py`, MIT), with its constants. The state is in Redis too, so every
worker reads and moves the same limit:

- slow start: until the first rate limit, a saturated round of clean calls doubles the limit;
- after that, a saturated round grows it by `max(1, 5%)`, rounded up to a multiple of 5 above 10;
- a rate limit cuts it to 0.8x (rounded down the same way), at most once per 15 s cooldown, and
  any rate limit — debounced or not — restarts the round, so a debounced 429 still blocks growth;
- a transient error (5xx, network) is neutral: that call does not count toward a round;
- a round is `max(limit, 4)` clean calls; it grows the limit only if in-flight reached 80% of the
  limit during it, since a limit that never binds says nothing about the provider's capacity;
- successes and in-flight peaks seen during the cooldown are ignored: they are pre-cut traffic.

Times come from Redis's own clock (`TIME`), so workers whose clocks disagree still agree on when
a lease expires and when a cooldown ends. Every read-modify-write is an optimistic transaction
(`WATCH`/`MULTI`): the logic stays in Python, where a test can drive it, rather than in a Lua
script. A Redis error while acquiring propagates: whether a call may run unbounded while Redis is
down is the caller's decision, not this module's. A Redis error while releasing does not: the call
has already run (and been paid for), and the lease's expiry frees the slot anyway.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import random
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any, Literal

import redis
import structlog

log = structlog.get_logger(__name__)

Outcome = Literal["ok", "rate_limited", "transient"]
_OUTCOMES: frozenset[str] = frozenset({"ok", "rate_limited", "transient"})

# The braces are a Redis Cluster hash tag: one transaction watches both keys, so they must share
# a slot.
_SLOTS = "tracely:llm:conc:{{{scope}}}:slots"
_STATE = "tracely:llm:conc:{{{scope}}}:state"
# A (key, model) pair nobody called for a day starts over at the initial limit.
_STATE_IDLE_TTL_S = 86_400
# A waiter at a full limit retries after a delay that doubles from the first to the last value,
# jittered: many waiters on one saturated pair must neither hammer the Redis that is also the
# Celery broker nor retry in lockstep.
_POLL_FIRST_S = 0.05
_POLL_MAX_S = 1.0

# Inspect's AdaptiveConcurrency defaults and controller constants.
_COOLDOWN_S = 15.0
_DECREASE_FACTOR = 0.8
_SCALE_UP_PERCENT = 0.05
_ROUND_SIZE_FLOOR = 4
_SATURATION_THRESHOLD = 0.8


class LimiterTimeout(TimeoutError):
    """No slot for this (key, model) freed up within the caller's timeout."""


@dataclass(frozen=True)
class _State:
    limit: int
    cooldown_until: float = 0.0
    successes: int = 0  # clean calls in the current round
    peak: int = 0  # highest in-flight count seen at an acquire in the current round
    cut_seen: bool = False  # a rate limit ended slow start

    def fields(self) -> dict[str, str]:
        return {
            "limit": str(self.limit),
            "cooldown_until": repr(self.cooldown_until),
            "successes": str(self.successes),
            "peak": str(self.peak),
            "cut_seen": "1" if self.cut_seen else "0",
        }


def _ceil_to_nice(value: int) -> int:
    """Smallest 'nice' integer >= value: multiples of 5 from 10 up, integers below."""
    return max(1, value) if value < 10 else ((value + 4) // 5) * 5


def _floor_to_nice(value: int) -> int:
    """Largest 'nice' integer <= value: multiples of 5 from 10 up, integers below."""
    return max(1, value) if value < 10 else (value // 5) * 5


def _now(client: Any) -> float:
    seconds, micros = client.time()
    return float(seconds) + float(micros) / 1_000_000


class ConcurrencyLimiter:
    """Redis-backed slots per (API key, model) with an adaptive limit.

    Args:
        client: A synchronous redis-py client.
        initial: The limit a (key, model) pair starts at.
        minimum: The floor a rate-limit cut stops at.
        maximum: The ceiling growth stops at.
        lease_ttl_s: How long a held slot survives its holder. Must outlast what one slot is
            held for (one chat call with its retries, or one HTTP attempt of a structured call):
            a call still running past it no longer counts toward the limit.
        sleep: Waits between two attempts at a full limit (a fake clock in tests).
    """

    def __init__(
        self,
        client: Any,
        *,
        initial: int,
        minimum: int,
        maximum: int,
        lease_ttl_s: float,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if minimum < 1:
            raise ValueError(f"llm concurrency minimum must be >= 1 (got {minimum})")
        if maximum < minimum:
            raise ValueError(f"llm concurrency maximum ({maximum}) must be >= minimum ({minimum})")
        if not minimum <= initial <= maximum:
            raise ValueError(
                f"llm concurrency initial ({initial}) must be within [{minimum}, {maximum}]"
            )
        if not (math.isfinite(lease_ttl_s) and lease_ttl_s > 0):
            raise ValueError(f"llm concurrency lease_ttl_s must be > 0 (got {lease_ttl_s})")
        self._client = client
        self._initial = initial
        self._min = minimum
        self._max = maximum
        self._lease_ttl_s = lease_ttl_s
        self._sleep = sleep

    @contextlib.contextmanager
    def acquire(self, key: str, model: str, timeout_s: float) -> Iterator[None]:
        """Hold one slot of the (key, model) limit for the enclosed call.

        Args:
            key: The API key the call spends. Only its hash is stored.
            model: The model id the call goes to.
            timeout_s: How long to wait for a free slot. 0 tries once.

        Raises:
            LimiterTimeout: No slot freed up within `timeout_s`.
        """
        if not (math.isfinite(timeout_s) and timeout_s >= 0):
            raise ValueError(f"timeout_s must be a finite value >= 0 (got {timeout_s})")
        scope = _scope(key, model)
        slots = _SLOTS.format(scope=scope)
        lease = uuid.uuid4().hex
        deadline: float | None = None
        delay = _POLL_FIRST_S
        while True:
            acquired, now = self._try_acquire(slots, _STATE.format(scope=scope), lease)
            if acquired:
                break
            deadline = now + timeout_s if deadline is None else deadline
            if now >= deadline:
                raise LimiterTimeout(f"no free slot for {model} within {timeout_s:g}s")
            self._sleep(min(random.uniform(delay / 2, delay), deadline - now))
            delay = min(delay * 2, _POLL_MAX_S)
        try:
            yield
        finally:
            try:
                # Removing only our own lease: if it already expired, a successor's slot is
                # untouched.
                self._client.zrem(slots, lease)
            except redis.RedisError as exc:
                # Raising here would replace the call's own result or error with this one, and a
                # caller could not tell it from a failed acquire and re-run a paid call. The
                # lease still expires after `lease_ttl_s`: the slot is lost until then, not leaked.
                log.warning("llm_concurrency_release_failed", model=model, error=repr(exc))

    def report(self, key: str, model: str, outcome: Outcome) -> None:
        """Feed one finished call's outcome to the (key, model) limit.

        Args:
            key: The API key the call spent.
            model: The model id the call went to.
            outcome: "ok" for a call that succeeded without a retry, "rate_limited" for a 429 (or
                a provider's equivalent), "transient" for a 5xx or network error, or a success
                that needed a retry for one.
        """
        if outcome not in _OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(_OUTCOMES)} (got {outcome!r})")
        state_key = _STATE.format(scope=_scope(key, model))
        if outcome == "transient":
            return  # neutral by design: such a call neither grows nor cuts the limit
        with self._client.pipeline() as pipe:
            while True:
                try:
                    pipe.watch(state_key)
                    now = _now(pipe)
                    old = self._read(pipe, state_key)
                    new, reason = self._next(old, outcome, now)
                    pipe.multi()
                    pipe.hset(state_key, mapping=new.fields())
                    pipe.expire(state_key, _STATE_IDLE_TTL_S)
                    pipe.execute()
                    break
                except redis.WatchError:
                    continue  # another worker moved the state first: recompute from theirs
        if reason is not None:
            log.info(
                "llm_concurrency_limit", model=model, old=old.limit, new=new.limit, reason=reason
            )

    def limit(self, key: str, model: str) -> int:
        """The (key, model) pair's current limit."""
        return self._read(self._client, _STATE.format(scope=_scope(key, model))).limit

    def in_use(self, key: str, model: str) -> int:
        """How many slots of the (key, model) limit are held right now: the leases not yet expired
        by Redis's clock, counted by the same rule `_try_acquire` admits by."""
        slots = _SLOTS.format(scope=_scope(key, model))
        now = _now(self._client)
        return int(self._client.zcount(slots, f"({now!r}", "+inf"))

    def _try_acquire(self, slots: str, state_key: str, lease: str) -> tuple[bool, float]:
        """One attempt at a slot. Returns whether it was taken and Redis's time of the attempt."""
        # An EXEC went out. redis-py raises WatchError for a reply that timed out while watching,
        # even when Redis applied the transaction: the lease may already be booked.
        sent = False
        with self._client.pipeline() as pipe:
            while True:
                try:
                    pipe.watch(slots, state_key)
                    now = _now(pipe)
                    score = pipe.zscore(slots, lease) if sent else None
                    if score is not None and float(score) > now:
                        pipe.reset()
                        return True, now
                    state = self._read(pipe, state_key)
                    # Expired leases are pruned inside the transaction below: a write before
                    # MULTI would itself invalidate the WATCH.
                    held = int(pipe.zcount(slots, f"({now!r}", "+inf"))
                    if held >= state.limit:
                        pipe.reset()
                        return False, now
                    pipe.multi()
                    pipe.zremrangebyscore(slots, "-inf", now)
                    pipe.zadd(slots, {lease: now + self._lease_ttl_s})
                    # Every lease in the set expires by then, so an idle set goes with them.
                    pipe.expire(slots, math.ceil(self._lease_ttl_s) + 1)
                    # The peak is sampled on acquire, with this slot counted: sampled on release,
                    # a fully used limit of 4 would never show more than 3 in flight. Not during
                    # a cooldown, whose traffic was admitted at the old limit.
                    if now >= state.cooldown_until and held + 1 > state.peak:
                        pipe.hset(state_key, "peak", str(held + 1))
                        pipe.expire(state_key, _STATE_IDLE_TTL_S)
                    sent = True
                    pipe.execute()
                    return True, now
                except redis.WatchError:
                    continue
                except redis.RedisError:
                    if sent:
                        # The caller sees a failed acquire, so nothing would ever release a
                        # lease booked after all: take it back, or it holds a slot until it
                        # expires.
                        try:
                            self._client.zrem(slots, lease)
                        except redis.RedisError as exc:
                            log.warning("llm_concurrency_release_failed", error=repr(exc))
                    raise

    def _read(self, client: Any, state_key: str) -> _State:
        raw = client.hgetall(state_key)
        if not raw:
            return _State(limit=self._initial)
        f = {(k.decode() if isinstance(k, bytes) else k): v for k, v in raw.items()}
        if "limit" not in f:  # only a peak was written so far
            return _State(limit=self._initial, peak=int(f["peak"]))
        return _State(
            # A redeploy may narrow the bounds: the stored limit follows them.
            limit=min(max(int(f["limit"]), self._min), self._max),
            cooldown_until=float(f["cooldown_until"]),
            successes=int(f["successes"]),
            peak=int(f["peak"]),
            cut_seen=int(f["cut_seen"]) == 1,
        )

    def _next(self, s: _State, outcome: Outcome, now: float) -> tuple[_State, str | None]:
        """The state after an "ok" or "rate_limited" report, and why the limit moved, if it did."""
        if outcome == "rate_limited":
            restarted = replace(s, successes=0, peak=0, cut_seen=True)
            if now < s.cooldown_until:
                return restarted, None
            new = max(_floor_to_nice(int(s.limit * _DECREASE_FACTOR)), self._min)
            cut = replace(restarted, limit=new, cooldown_until=now + _COOLDOWN_S)
            return cut, ("rate_limit" if new != s.limit else None)
        if now < s.cooldown_until:
            return s, None  # in flight before the cut: no evidence about the new limit
        successes = s.successes + 1
        if successes < max(s.limit, _ROUND_SIZE_FLOOR):
            return replace(s, successes=successes), None
        ended = replace(s, successes=0, peak=0)
        if s.peak < _SATURATION_THRESHOLD * s.limit:
            return ended, None  # the limit never bound this round
        if s.cut_seen:
            new = _ceil_to_nice(s.limit + max(1, round(s.limit * _SCALE_UP_PERCENT)))
            reason = "steady_state_up"
        else:
            new, reason = s.limit * 2, "slow_start"
        new = min(new, self._max)
        return replace(ended, limit=new), (reason if new != s.limit else None)


def _scope(key: str, model: str) -> str:
    if not key or not model:
        raise ValueError(f"key and model are both required (model={model!r})")
    return f"{hashlib.sha256(key.encode()).hexdigest()[:12]}:{model}"


def shared_limiter() -> ConcurrencyLimiter:
    """The deployment's limiter: the worker's Redis client and the `llm_concurrency_*` settings."""
    from tracely.config import settings
    from tracely.infrastructure.redis_client import sync_redis

    return ConcurrencyLimiter(
        sync_redis(),
        initial=settings.llm_concurrency_initial,
        minimum=settings.llm_concurrency_min,
        maximum=settings.llm_concurrency_max,
        lease_ttl_s=settings.llm_concurrency_lease_ttl_s,
    )
