"""One live tick per audit chain, however many times the chain is (re)started.

A run advances as chains of ticks, each tick queuing the next. Nothing can see whether a chain is
dead or its tick is only waiting in a long queue, so the watchdog and `/resume` restart both, and
every restart of a live chain used to add one more tick for the rest of the run.

Each tick now carries its chain's step number and may run only while that is the current step; it
moves the step on as it starts. A restart queues the CURRENT step again: whichever copy arrives
first runs, the other is discarded. Superseding the waiting tick instead would let a queue slower
than `AUDIT_STALE_S` restart a run for ever without running it.

The steps live in Redis, beside the messages they number. Best-effort: on a Redis error the tick
runs, `UNGATED`, and takes its chain over from wherever it stands.
"""

from __future__ import annotations

import redis

from tracely.config import settings

UNGATED = -1  # runs whatever the step: the first tick of a run, or one queued by an older release
_KEY = "tracely:audit:chain:{run}:{chain}"
_TTL_SECONDS = 7 * 24 * 3600

# KEYS[1] = the chain, ARGV = the tick's step, TTL. Returns the next step, or -1 for a duplicate.
_TAKE = """
local step = tonumber(ARGV[1])
local current = tonumber(redis.call('GET', KEYS[1]) or math.max(step, 0))
if step >= 0 and step ~= current then return -1 end
redis.call('SET', KEYS[1], string.format('%d', current + 1), 'EX', ARGV[2])
return current + 1
"""

_client: redis.Redis | None = None


def _get_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(settings.redis_url)
    return _client


def take(run_id: str, chain: int, step: int) -> int | None:
    """Start this tick: the step its successor must carry, or None when it is a duplicate."""
    try:
        following = int(_get_client().eval(_TAKE, 1, _KEY.format(run=run_id, chain=chain), step, _TTL_SECONDS))
    except redis.RedisError:
        return UNGATED
    return None if following < 0 else following


def current(run_id: str, chain: int) -> int:
    """The step a restart of this chain must queue."""
    try:
        return int(_get_client().get(_KEY.format(run=run_id, chain=chain)) or 0)
    except redis.RedisError:
        return UNGATED
