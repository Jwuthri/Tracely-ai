"""The shared (API key, model) concurrency limiter — infrastructure/llm/limiter.py.

Redis is faked in memory with the few commands the limiter uses, WATCH/MULTI included (a write
by anyone to a watched key fails the transaction, as on a real server), and its `TIME` reads a
fake clock that the limiter's `sleep` advances. No real sleep is longer than 10 ms.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any

import pytest
import redis
from structlog.testing import capture_logs

from tracely.config import Settings

from tracely.infrastructure.llm import limiter as lim
from tracely.infrastructure.llm import provider

KEY = "sk-or-v1-secret"
MODEL = "openai/gpt-6-luna"


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self._now = start
        self._lock = threading.Lock()

    def now(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds

    def sleep(self, seconds: float) -> None:
        """Fake time passes; a sliver of real time lets other threads run."""
        self.advance(seconds)
        time.sleep(0.001)


class FakeRedis:
    """Sorted sets, hashes, EXPIRE, TIME and optimistic transactions, guarded by one lock."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.lock = threading.RLock()
        self.data: dict[str, Any] = {}
        self.expires: dict[str, float] = {}
        self.versions: dict[str, int] = {}
        # Runs once, just before the next EXEC: another worker's write landing mid-transaction.
        self.before_exec: Callable[[], None] | None = None
        # Runs before every EXEC, outside the lock: lets a test line up several transactions.
        self.each_exec: Callable[[], None] | None = None

    # ── storage helpers (call with the lock held) ────────────────────────────
    def _live(self, key: str) -> Any:
        exp = self.expires.get(key)
        if exp is not None and self.clock.now() >= exp:
            self.data.pop(key, None)
            self.expires.pop(key, None)
        return self.data.get(key)

    def _touch(self, key: str) -> None:
        self.versions[key] = self.versions.get(key, 0) + 1

    def apply(self, op: str, *args: Any, **kwargs: Any) -> Any:
        with self.lock:
            return getattr(self, f"_{op}")(*args, **kwargs)

    def _time(self) -> tuple[int, int]:
        now = self.clock.now()
        return int(now), int(round((now - int(now)) * 1_000_000))

    def _zcount(self, key: str, lo: str, hi: str) -> int:
        assert lo.startswith("(") and hi == "+inf"
        floor = float(lo[1:])
        return sum(1 for score in (self._live(key) or {}).values() if score > floor)

    def _zremrangebyscore(self, key: str, lo: str, hi: float) -> int:
        assert lo == "-inf"
        zset = self._live(key) or {}
        gone = [m for m, score in zset.items() if score <= hi]
        for m in gone:
            del zset[m]
        self._touch(key)
        return len(gone)

    def _zadd(self, key: str, mapping: dict[str, float]) -> int:
        zset = self._live(key)
        if zset is None:
            zset = self.data[key] = {}
        zset.update(mapping)
        self._touch(key)
        return len(mapping)

    def _zrem(self, key: str, member: str) -> int:
        zset = self._live(key) or {}
        removed = int(zset.pop(member, None) is not None)
        self._touch(key)
        return removed

    def _zscore(self, key: str, member: str) -> float | None:
        return (self._live(key) or {}).get(member)

    def _hgetall(self, key: str) -> dict[bytes, bytes]:
        return {k.encode(): v.encode() for k, v in (self._live(key) or {}).items()}

    def _hset(
        self,
        key: str,
        field: str | None = None,
        value: str | None = None,
        mapping: dict[str, str] | None = None,
    ) -> int:
        h = self._live(key)
        if h is None:
            h = self.data[key] = {}
        h.update(mapping or {field: value})
        self._touch(key)
        return 1

    def _expire(self, key: str, seconds: int) -> bool:
        if self._live(key) is None:
            return False
        self.expires[key] = self.clock.now() + seconds
        return True

    # ── the client surface the limiter calls ─────────────────────────────────
    def time(self) -> tuple[int, int]:
        return self.apply("time")

    def hgetall(self, key: str) -> dict[bytes, bytes]:
        return self.apply("hgetall", key)

    def zrem(self, key: str, member: str) -> int:
        return self.apply("zrem", key, member)

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, r: FakeRedis) -> None:
        self.r = r
        self.watched: dict[str, int] = {}
        self.queue: list[tuple[str, tuple[Any, ...], dict[str, Any]]] | None = None

    def __enter__(self) -> FakePipeline:
        return self

    def __exit__(self, *exc: object) -> None:
        self.reset()

    def reset(self) -> None:
        self.watched, self.queue = {}, None

    def watch(self, *keys: str) -> None:
        with self.r.lock:
            self.watched = {k: self.r.versions.get(k, 0) for k in keys}

    def multi(self) -> None:
        self.queue = []

    def execute(self) -> list[Any]:
        assert self.queue is not None
        if self.r.each_exec is not None:
            self.r.each_exec()
        hook, self.r.before_exec = self.r.before_exec, None
        if hook is not None:
            hook()
        try:
            with self.r.lock:
                if any(self.r.versions.get(k, 0) != v for k, v in self.watched.items()):
                    raise redis.WatchError("watched key changed")
                return [self.r.apply(op, *a, **kw) for op, a, kw in self.queue]
        finally:
            self.reset()

    def __getattr__(self, op: str) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            if self.queue is None:  # immediate mode, as after WATCH
                return self.r.apply(op, *args, **kwargs)
            self.queue.append((op, args, kwargs))
            return self

        return call


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def fake(clock: FakeClock) -> FakeRedis:
    return FakeRedis(clock)


def make(fake: FakeRedis, **overrides: Any) -> lim.ConcurrencyLimiter:
    kwargs: dict[str, Any] = {"initial": 20, "minimum": 10, "maximum": 100, "lease_ttl_s": 300}
    kwargs.update(overrides)
    return lim.ConcurrencyLimiter(fake, sleep=fake.clock.sleep, **kwargs)


# ── the semaphore ────────────────────────────────────────────────────────────
def test_limit_one_two_threads_never_overlap(fake: FakeRedis) -> None:
    limiter = make(fake, initial=1, minimum=1, maximum=1)
    inside, peak, entries, booked = 0, 0, 0, 0
    guard = threading.Lock()
    errors: list[BaseException] = []
    gate = threading.Barrier(2, timeout=5)

    def both_read_before_either_books() -> None:
        # The race the transaction guards against: both threads have seen the slot free before
        # either one books it. Only the first two bookings meet here; later attempts run freely.
        nonlocal booked
        with guard:
            booked += 1
            first_two = booked <= 2
        if first_two:
            gate.wait()

    fake.each_exec = both_read_before_either_books

    def call() -> None:
        nonlocal inside, peak, entries
        try:
            with limiter.acquire(KEY, MODEL, timeout_s=60):
                with guard:
                    inside, entries = inside + 1, entries + 1
                    peak = max(peak, inside)
                for _ in range(5):  # a 0.5 s critical section, in fake time
                    fake.clock.sleep(0.1)
                with guard:
                    inside -= 1
        except BaseException as exc:  # surfaced below: a thread's failure must fail the test
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    assert entries == 2
    assert peak == 1


def test_full_limit_times_out_and_release_frees_the_slot(fake: FakeRedis) -> None:
    limiter = make(fake, initial=2, minimum=1, maximum=2)
    with limiter.acquire(KEY, MODEL, 0), limiter.acquire(KEY, MODEL, 0):
        start = fake.clock.now()
        with pytest.raises(lim.LimiterTimeout):
            with limiter.acquire(KEY, MODEL, timeout_s=1.0):
                pass
        # It waited, polling, for the whole timeout, and not past it.
        assert fake.clock.now() - start == pytest.approx(1.0, abs=1e-3)
    with limiter.acquire(KEY, MODEL, 0):
        pass


def test_a_waiter_backs_off_instead_of_polling_every_fifty_ms(fake: FakeRedis) -> None:
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        fake.clock.advance(seconds)

    limiter = lim.ConcurrencyLimiter(
        fake, initial=1, minimum=1, maximum=1, lease_ttl_s=300, sleep=sleep
    )
    with limiter.acquire(KEY, MODEL, 0):
        with pytest.raises(lim.LimiterTimeout):
            with limiter.acquire(KEY, MODEL, timeout_s=60):
                pass
    # Each wait is jittered within [delay / 2, delay], the delay doubling from 50 ms to 1 s, so
    # these bounds hold for any draw. A fixed 50 ms poll would make 1200 attempts.
    assert 60 <= len(waits) <= 125
    assert max(waits) <= 1.0
    assert sum(waits) == pytest.approx(60)


def test_killed_holder_frees_its_slot_after_the_lease_ttl(fake: FakeRedis) -> None:
    limiter = make(fake, initial=1, minimum=1, maximum=1, lease_ttl_s=30)
    # A worker that dies holding the slot runs no `finally`. The reference is kept so that
    # garbage collection does not close the generator, which would release it.
    dead = limiter.acquire(KEY, MODEL, 0)
    dead.__enter__()
    with pytest.raises(lim.LimiterTimeout):
        with limiter.acquire(KEY, MODEL, timeout_s=1):
            pass
    fake.clock.advance(30)
    with limiter.acquire(KEY, MODEL, 0):
        pass


def test_an_expired_holder_releasing_late_leaves_its_successor_counted(fake: FakeRedis) -> None:
    limiter = make(fake, initial=1, minimum=1, maximum=1, lease_ttl_s=30)
    slow = limiter.acquire(KEY, MODEL, 0)
    slow.__enter__()
    fake.clock.advance(31)
    with limiter.acquire(KEY, MODEL, 0):
        slow.__exit__(None, None, None)  # the overrun call finishes: removes only its own lease
        with pytest.raises(lim.LimiterTimeout):
            with limiter.acquire(KEY, MODEL, 0):
                pass


def test_slots_are_per_key_and_model_and_the_key_is_never_stored(fake: FakeRedis) -> None:
    limiter = make(fake, initial=1, minimum=1, maximum=1)
    with limiter.acquire(KEY, MODEL, 0):
        with limiter.acquire(KEY, "anthropic/claude-opus-5-5", 0):
            with limiter.acquire("sk-other", MODEL, 0):
                pass
        assert fake.data
        assert all(KEY not in k for k in fake.data)


def failing_release(fake: FakeRedis) -> None:
    def zrem(key: str, member: str) -> int:
        raise redis.TimeoutError("Timeout reading from socket")

    fake.zrem = zrem  # type: ignore[method-assign]


def test_a_release_redis_cannot_answer_leaves_the_calls_result_alone(fake: FakeRedis) -> None:
    limiter = make(fake, initial=1, minimum=1, maximum=1, lease_ttl_s=30)
    failing_release(fake)
    with capture_logs() as logs:
        with limiter.acquire(KEY, MODEL, 0):
            result = "the paid call's answer"
    assert result == "the paid call's answer"
    assert [(e["event"], e["model"]) for e in logs] == [("llm_concurrency_release_failed", MODEL)]
    assert all(KEY not in str(e) for e in logs)
    with pytest.raises(lim.LimiterTimeout):  # the slot stays counted until its lease expires
        with limiter.acquire(KEY, MODEL, 0):
            pass
    fake.clock.advance(30)
    with limiter.acquire(KEY, MODEL, 0):
        pass


def test_a_release_redis_cannot_answer_leaves_the_calls_error_alone(fake: FakeRedis) -> None:
    limiter = make(fake)
    failing_release(fake)
    with pytest.raises(ValueError, match="provider 400"):
        with limiter.acquire(KEY, MODEL, 0):
            raise ValueError("provider 400: bad request")


def test_a_slot_taken_mid_transaction_is_not_booked_twice(fake: FakeRedis) -> None:
    limiter = make(fake, initial=1, minimum=1, maximum=1)
    rival = make(fake, initial=1, minimum=1, maximum=1)
    held = []

    def rival_takes_the_slot() -> None:
        slot = rival.acquire(KEY, MODEL, 0)
        slot.__enter__()
        held.append(slot)

    fake.before_exec = rival_takes_the_slot
    with pytest.raises(lim.LimiterTimeout):
        with limiter.acquire(KEY, MODEL, 0):
            pass
    assert held
    assert sum(len(v) for k, v in fake.data.items() if k.endswith(":slots")) == 1


class LateReplyRedis(FakeRedis):
    """The next `late` EXECs are applied, but their reply is lost: redis-py then raises WatchError
    (a socket timeout while watching). With `then_down`, Redis stops answering transactions."""

    def __init__(self, clock: FakeClock, *, then_down: bool) -> None:
        super().__init__(clock)
        self.late = 0
        self.then_down = then_down
        self.down = False

    def zcount(self, key: str, lo: str, hi: str) -> int:
        return self.apply("zcount", key, lo, hi)

    def pipeline(self) -> FakePipeline:
        return LateReplyPipeline(self)


class LateReplyPipeline(FakePipeline):
    r: LateReplyRedis

    def watch(self, *keys: str) -> None:
        if self.r.down:
            raise redis.ConnectionError("Error 111 connecting to redis:6379. Connection refused.")
        super().watch(*keys)

    def execute(self) -> list[Any]:
        out = super().execute()  # Redis applied the transaction
        if self.r.late:
            self.r.late -= 1
            self.r.down = self.r.then_down
            raise redis.WatchError("A TimeoutError occurred while watching one or more keys")
        return out


@pytest.mark.parametrize("then_down", [False, True])
def test_a_slot_booked_whose_reply_was_lost_is_never_left_behind(
    clock: FakeClock, then_down: bool
) -> None:
    """Limit 10 with 9 held: our transaction books the tenth slot, but its reply is lost. The retry
    finds the lease ours instead of waiting on it; a retry that Redis no longer answers takes the
    lease back. Either way no slot stays held once every call has ended."""
    fake = LateReplyRedis(clock, then_down=then_down)
    limiter = make(fake, initial=10, minimum=10, maximum=10, lease_ttl_s=420)
    with ExitStack() as others:
        for _ in range(9):
            others.enter_context(limiter.acquire(KEY, MODEL, 0))
        fake.late = 1
        if then_down:
            with pytest.raises(redis.ConnectionError):
                with limiter.acquire(KEY, MODEL, timeout_s=10):
                    pass
        else:
            started = clock.now()
            with limiter.acquire(KEY, MODEL, timeout_s=10):
                assert limiter.in_use(KEY, MODEL) == 10
            assert clock.now() == started  # it never waited on its own lease
    assert limiter.in_use(KEY, MODEL) == 0


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"minimum": 0, "initial": 1, "maximum": 5}, "minimum"),
        ({"minimum": 10, "initial": 10, "maximum": 5}, "maximum"),
        ({"minimum": 10, "initial": 5, "maximum": 100}, "initial"),
        ({"lease_ttl_s": 0}, "lease_ttl_s"),
    ],
)
def test_invalid_bounds_are_refused(fake: FakeRedis, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make(fake, **kwargs)


def test_invalid_calls_are_refused(fake: FakeRedis) -> None:
    limiter = make(fake)
    with pytest.raises(ValueError, match="outcome"):
        limiter.report(KEY, MODEL, "teapot")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timeout_s"):
        with limiter.acquire(KEY, MODEL, timeout_s=-1):
            pass
    with pytest.raises(ValueError, match="required"):
        limiter.limit("", MODEL)


# ── the adaptive limit ───────────────────────────────────────────────────────
def saturated_round(limiter: lim.ConcurrencyLimiter, outcome: lim.Outcome = "ok") -> None:
    """Fill the current limit, then report every call: one full round at 100% saturation."""
    n = limiter.limit(KEY, MODEL)
    with ExitStack() as stack:
        for _ in range(n):
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    for _ in range(max(n, 4)):
        limiter.report(KEY, MODEL, outcome)


def test_rate_limit_cuts_once_per_cooldown(fake: FakeRedis) -> None:
    limiter = make(fake)
    limiter.report(KEY, MODEL, "rate_limited")
    assert limiter.limit(KEY, MODEL) == 15  # floor_to_nice(int(20 * 0.8))
    fake.clock.advance(14)
    limiter.report(KEY, MODEL, "rate_limited")
    assert limiter.limit(KEY, MODEL) == 15  # debounced
    fake.clock.advance(1)
    limiter.report(KEY, MODEL, "rate_limited")
    assert limiter.limit(KEY, MODEL) == 10  # floor_to_nice(12), and the 10 floor


def test_a_cut_landing_mid_report_is_not_overwritten(fake: FakeRedis) -> None:
    limiter, rival = make(fake), make(fake)
    fake.before_exec = lambda: rival.report(KEY, MODEL, "rate_limited")
    limiter.report(KEY, MODEL, "ok")  # recomputed from the rival's state, not written over it
    assert limiter.limit(KEY, MODEL) == 15


def test_cut_stops_at_the_minimum(fake: FakeRedis) -> None:
    limiter = make(fake, initial=11)
    limiter.report(KEY, MODEL, "rate_limited")
    assert limiter.limit(KEY, MODEL) == 10


def test_slow_start_doubles_until_the_first_rate_limit_then_grows_five_percent(
    fake: FakeRedis,
) -> None:
    limiter = make(fake)
    saturated_round(limiter)
    assert limiter.limit(KEY, MODEL) == 40
    saturated_round(limiter)
    assert limiter.limit(KEY, MODEL) == 80
    saturated_round(limiter)
    assert limiter.limit(KEY, MODEL) == 100  # clamped to the maximum
    limiter.report(KEY, MODEL, "rate_limited")
    assert limiter.limit(KEY, MODEL) == 80
    fake.clock.advance(15)
    saturated_round(limiter)
    assert limiter.limit(KEY, MODEL) == 85  # 80 + max(1, 5%)


def test_growth_needs_eighty_percent_saturation(fake: FakeRedis) -> None:
    limiter = make(fake)
    with ExitStack() as stack:
        for _ in range(15):  # 75% of 20 in flight at the peak
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    for _ in range(20):
        limiter.report(KEY, MODEL, "ok")
    assert limiter.limit(KEY, MODEL) == 20
    with ExitStack() as stack:
        for _ in range(16):  # 80%
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    for _ in range(20):
        limiter.report(KEY, MODEL, "ok")
    assert limiter.limit(KEY, MODEL) == 40


def test_calls_during_the_cooldown_do_not_count(fake: FakeRedis) -> None:
    limiter = make(fake)
    limiter.report(KEY, MODEL, "rate_limited")  # 20 -> 15
    saturated_round(limiter)  # in flight before the cut: ignored
    assert limiter.limit(KEY, MODEL) == 15
    fake.clock.advance(15)
    saturated_round(limiter)
    assert limiter.limit(KEY, MODEL) == 20  # 15 + 1, rounded up to a multiple of 5


def test_peaks_reached_during_the_cooldown_do_not_count(fake: FakeRedis) -> None:
    limiter = make(fake)
    limiter.report(KEY, MODEL, "rate_limited")  # 20 -> 15, cooldown
    with ExitStack() as stack:
        for _ in range(15):  # a full limit in flight, but admitted during the cooldown
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    fake.clock.advance(15)
    for _ in range(15):  # a full round after the cooldown that never filled the limit
        limiter.report(KEY, MODEL, "ok")
    assert limiter.limit(KEY, MODEL) == 15


def test_successes_during_the_cooldown_do_not_count(fake: FakeRedis) -> None:
    limiter = make(fake)
    limiter.report(KEY, MODEL, "rate_limited")  # 20 -> 15, cooldown
    for _ in range(14):
        limiter.report(KEY, MODEL, "ok")
    fake.clock.advance(15)
    with ExitStack() as stack:
        for _ in range(15):
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    limiter.report(KEY, MODEL, "ok")  # the round's first counted success, not its fifteenth
    assert limiter.limit(KEY, MODEL) == 15
    for _ in range(14):
        limiter.report(KEY, MODEL, "ok")
    assert limiter.limit(KEY, MODEL) == 20


@pytest.mark.parametrize(("limit", "round_size"), [(1, 4), (2, 4), (4, 4), (6, 6)])
def test_a_round_is_the_limit_but_never_fewer_than_four_calls(
    fake: FakeRedis, limit: int, round_size: int
) -> None:
    limiter = make(fake, initial=limit, minimum=1, maximum=100)
    with ExitStack() as stack:
        for _ in range(limit):
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    for _ in range(round_size - 1):
        limiter.report(KEY, MODEL, "ok")
    assert limiter.limit(KEY, MODEL) == limit
    limiter.report(KEY, MODEL, "ok")
    assert limiter.limit(KEY, MODEL) == 2 * limit  # slow start


def test_a_success_whose_write_collides_with_another_is_still_counted(fake: FakeRedis) -> None:
    limiter, rival = make(fake, initial=4, minimum=1), make(fake, initial=4, minimum=1)
    with ExitStack() as stack:
        for _ in range(4):
            stack.enter_context(limiter.acquire(KEY, MODEL, 0))
    limiter.report(KEY, MODEL, "ok")
    limiter.report(KEY, MODEL, "ok")
    fake.before_exec = lambda: rival.report(KEY, MODEL, "ok")  # the third, landing mid-write
    limiter.report(KEY, MODEL, "ok")  # retried on the rival's state: the fourth, ending the round
    assert limiter.limit(KEY, MODEL) == 8


def test_transient_errors_neither_cut_nor_count(fake: FakeRedis) -> None:
    limiter = make(fake)
    saturated_round(limiter, outcome="transient")
    assert limiter.limit(KEY, MODEL) == 20
    limiter.report(KEY, MODEL, "transient")
    assert limiter.limit(KEY, MODEL) == 20


def test_the_limit_is_shared_by_every_limiter_on_the_same_redis(fake: FakeRedis) -> None:
    worker_a, worker_b = make(fake), make(fake)
    worker_a.report(KEY, MODEL, "rate_limited")
    assert worker_b.limit(KEY, MODEL) == 15
    assert worker_b.limit(KEY, "another/model") == 20


def test_a_provider_that_rate_limits_above_five_settles_the_limit_near_five(
    fake: FakeRedis,
) -> None:
    limiter = make(fake, initial=20, minimum=1, maximum=100)
    capacity, waiting = 5, 50
    seen: list[int] = []
    for _ in range(400):  # one second of fake time per round of calls
        outcomes: list[lim.Outcome] = []
        with ExitStack() as stack:
            for _ in range(waiting):
                try:
                    stack.enter_context(limiter.acquire(KEY, MODEL, 0))
                except lim.LimiterTimeout:
                    break
                in_flight = len(outcomes) + 1
                outcomes.append("rate_limited" if in_flight > capacity else "ok")
        for outcome in outcomes:
            limiter.report(KEY, MODEL, outcome)
        seen.append(limiter.limit(KEY, MODEL))
        fake.clock.advance(1)
    settled = seen[-100:]
    assert min(settled) >= 4 and max(settled) <= 6
    assert sum(settled) / len(settled) == pytest.approx(5, abs=1)


def test_shared_limiter_reads_the_settings(
    monkeypatch: pytest.MonkeyPatch, fake: FakeRedis
) -> None:
    from tracely.config import settings
    from tracely.infrastructure import redis_client

    monkeypatch.setattr(redis_client, "sync_redis", lambda: fake)
    monkeypatch.setattr(settings, "llm_concurrency_initial", 12)
    assert lim.shared_limiter().limit(KEY, MODEL) == 12
    monkeypatch.setattr(settings, "llm_concurrency_min", 13)
    with pytest.raises(ValueError, match="initial"):
        lim.shared_limiter()


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, (10, 20, 100)),
        ({"llm_concurrency_max": 8}, (8, 8, 8)),  # Inspect's AdaptiveConcurrency(max=8)
        ({"llm_concurrency_max": 15}, (10, 15, 15)),
        ({"llm_concurrency_min": 1, "llm_concurrency_max": 15}, (1, 15, 15)),
        ({"llm_concurrency_min": 30}, (30, 30, 100)),
    ],
)
def test_bounds_left_at_their_default_follow_the_ones_given(
    env: dict[str, int], expected: tuple[int, int, int]
) -> None:
    s = Settings(_env_file=None, **env)  # type: ignore[call-arg]
    assert (s.llm_concurrency_min, s.llm_concurrency_initial, s.llm_concurrency_max) == expected


@pytest.mark.parametrize(
    "env",
    [
        {"llm_concurrency_min": 50, "llm_concurrency_max": 20},
        {"llm_concurrency_initial": 5, "llm_concurrency_min": 10},
        {"llm_concurrency_max": 0},
        {"llm_concurrency_lease_ttl_s": 0},
        {"llm_concurrency_lease_ttl_s": 300, "audit_lease_s": 420},
    ],
)
def test_contradictory_bounds_refuse_to_boot(env: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="LLM_CONCURRENCY_"):
        Settings(_env_file=None, **env)  # type: ignore[call-arg]


@pytest.mark.parametrize(("env", "ttl"), [
    ({}, 420),
    ({"audit_lease_s": 900}, 900),
    ({"llm_concurrency_lease_ttl_s": 1200}, 1200),
])
def test_a_held_slot_outlasts_the_slowest_run_chat_call(env: dict[str, int], ttl: int) -> None:
    s = Settings(_env_file=None, **env)  # type: ignore[call-arg]
    assert s.llm_concurrency_lease_ttl_s == ttl
    # `run_chat`'s worst case: retries start within the budget, the last attempt has its timeout
    slowest = provider._CHAT_RETRY_BUDGET_S + (
        s.audit_lease_s - provider._CHAT_RETRY_BUDGET_S - provider._CHAT_LEASE_MARGIN_S
    )
    assert s.llm_concurrency_lease_ttl_s >= slowest
