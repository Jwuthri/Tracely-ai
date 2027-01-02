"""Runs code evaluators: customer-written Python, always inside a throwaway sandbox.

The function never runs in the worker or the API. A batch of pending items from ONE project is
copied into a fresh container with no network, no mounts and none of our environment; the runner
there (`infrastructure/sandbox/code_runner.py`) forks once per call; the container is destroyed
when its results are read. It is never reused and never holds two projects' data. Inside it each
evaluator is a uid of its own that can write its own output and nothing else, so one check cannot
write another's verdict.

The worker usually has one slot, so nothing here waits for a check to finish:

    evaluate_trace / the thread pass  ──► enqueue()          a Redis list per project
    tracely.code_eval_start           ──► start()            build the batch, launch, return
    tracely.code_eval_collect         ──► collect()          poll, then write the scores

The CI gate is the exception. It already owns the slot and must read the scores it asked for, so it
calls `run_now()`, which does the same three steps in place.

How many sandboxes run at once is bounded per project and per deployment (see "the slots").

Jobs: `job=""` is the ingest queue of a project. An on-demand run and an editor test run each get a
job id of their own, so they neither wait behind ingest nor share its lock, and their rows are
streamed back to the API through a Redis list keyed by project AND job.
"""

from __future__ import annotations

import asyncio
import io
import json
import secrets
import tarfile
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import structlog

from tracely.config import settings
from tracely.domain.evaluation.evaluators.base import CONVERSATION
from tracely.domain.evaluation.evaluators.code import (
    CFG_CODE_RESULTS,
    KIND,
    code_error,
    code_items,
    code_result,
    item_json,
)
from tracely.domain.evaluation.results import RunContext
from tracely.domain.evaluation.text import user_message
from tracely.domain.traces.spans import root_span
from tracely.infrastructure.db import repositories
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.redis_client import async_redis, sync_redis
from tracely.infrastructure.sandbox import SandboxError, SandboxSpec, get_backend

log = structlog.get_logger()

UNAVAILABLE = (
    "Code evaluators can't run on this deployment: they need an isolated sandbox, and none is "
    "configured. On a single-tenant deployment, set SANDBOX_BACKEND=docker."
)

BUSY = "Too many runs of code evaluators are in progress in this workspace. Try again when one has finished."


class TooManyRuns(Exception):
    """The project already has MAX_JOBS_PER_PROJECT on-demand runs waiting or running."""


# ── limits ──────────────────────────────────────────────────────────────────
CALL_TIMEOUT_S = 5
CHECK_BUDGET_S = 60  # one evaluator's share of a batch, so a slow one cannot starve the others
BATCH_DEADLINE_S = 240
MAX_TARGETS = 50
MAX_CALLS = 2000
MAX_ITEM_BYTES = 2_000_000
MAX_BATCH_BYTES = 16_000_000
MAX_CHECKS = 10  # evaluators in one batch: each is a waiting process in a 64-process sandbox
MAX_RESULT_LINE = 5_000  # the runner writes one line per call, holding at most 4 KB of result
EXEC_TIMEOUT_S = 30  # the longest the worker waits on one command in a sandbox, whatever it does
MAX_ATTEMPTS = 3  # for OUR failures (a daemon hiccup); a check that fails is never retried
# Sandboxes at once (512 MB and one CPU each), and on-demand runs and editor tests waiting or running.
MAX_SANDBOXES = 4
MAX_SANDBOXES_PER_PROJECT = 2
MAX_JOBS_PER_PROJECT = 5
TEST_ITEMS = 8
TEST_ITEMS_PER_TARGET = 3
# The container outlives the batch so that a worker busy with something else can still read it.
_LIFETIME_S = 900

_DIR = "/tmp/run"
_FIRST_UID = 20_000  # evaluator n runs as 20000 + n, which is nobody else in any image
# The results are read by another uid, one no check runs as, so a check cannot tamper with the
# reading process. It is the uid the container's own `sleep` has.
_READ_UID = 65534
_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/tmp"}
_RUNNER = Path(__file__).parents[1] / "infrastructure" / "sandbox" / "code_runner.py"

# `code-` boxes have no rollout, so the audit reaper must leave them to their lifetime cap.
BOX_PREFIX = "code-"


def available() -> bool:
    return bool(settings.sandbox_backend)


def sandbox_spec(batch_id: str) -> SandboxSpec:
    """The audit sandbox's own posture (`container_kwargs`), with smaller bounds. `network` is ""
    and nothing can set it: an allowlisted audit's egress network is never offered to a check."""
    return SandboxSpec(
        image=settings.sandbox_image,
        hostname="checks",
        owner=settings.sandbox_owner,
        rollout_id=BOX_PREFIX + batch_id,
        user="1000",
        home="/tmp",
        network="",
        lifetime_s=_LIFETIME_S,
        memory="512m",
        cpus=1.0,
        pids=64,
        disk=settings.sandbox_disk,
    )


# ── one batch ───────────────────────────────────────────────────────────────


def _context(reader, project_id: str, target: dict) -> RunContext | None:
    """The same item `evaluate_trace` / the conversation pass would build, or None when it is gone
    or is one of Tracely's own recordings, which are never graded."""
    trace_id, thread_id = target.get("trace_id") or "", target["thread_id"]
    spans = (
        reader.read_spans(project_id, trace_id) if trace_id
        else reader.read_thread_spans(project_id, thread_id)
    )
    if not spans or any(s.get("internal_kind") for s in spans):
        return None
    root = root_span(spans)
    if trace_id:
        thread_id = next((s["conversation_id"] for s in spans if s.get("conversation_id")), trace_id)
    return RunContext(
        project_id, trace_id, root.get("agent_run_id") or trace_id, spans, root, thread_id=thread_id
    )


def prepare(project_id: str, targets: list[dict], specs: list[dict], *, reader=None, draft: bool = False) -> dict:
    """Read the targets and lay out the batch: `{files, plan, calls, used, left}`.

    `plan[i]` is the runner's call `i`: [evaluator, item]. `calls` says what each one is about; one
    that cannot be sent (too large) carries its own error instead. `left` is the targets that did
    not fit, for the next batch."""
    from tracely.infrastructure.spans import TraceReader

    reader = reader or TraceReader()
    # Evaluators past the first MAX_CHECKS wait for the next batch, with the same targets.
    wanted = {i for t in targets for i in t["ids"]}
    asked = [n for n, s in enumerate(specs) if s["id"] in wanted]
    later = {specs[n]["id"] for n in asked[MAX_CHECKS:]}
    postponed = [{**t, "ids": ids} for t in targets if (ids := [i for i in t["ids"] if i in later])]
    targets = [{**t, "ids": ids} for t in targets if (ids := [i for i in t["ids"] if i not in later])]
    files: dict[str, bytes] = {
        f"code/{n}.py": specs[n]["config"]["code"].encode() for n in asked[:MAX_CHECKS]
    }
    plan: list[list[int]] = []
    calls: list[dict] = []
    size = items = 0
    used: list[dict] = []
    for position, target in enumerate(targets):
        full = len(plan) >= (TEST_ITEMS if draft else MAX_CALLS) or size >= MAX_BATCH_BYTES
        if used and (full or len(used) >= MAX_TARGETS):
            left = targets[position:] + postponed
            return {"files": files, "plan": plan, "calls": calls, "used": used, "left": left}
        used.append(target)
        ctx = _context(reader, project_id, target)
        if ctx is None:
            continue
        item_index: dict[tuple, int] = {}  # two checks on one span read the same file
        for n, spec in enumerate(specs):
            if spec["id"] not in target["ids"]:
                continue
            found = code_items(ctx, spec["level"], spec["config"])
            for span_id, item in found[:TEST_ITEMS_PER_TARGET] if draft else found:
                call: dict[str, Any] = {"target": len(used) - 1, "spec": n, "span_id": span_id}
                key = (spec["level"] == CONVERSATION, span_id)
                body = b""
                if key not in item_index:
                    body = item_json(item)
                if draft:
                    text = (body or item_json(item)).decode()
                    call["item"] = text[:4000] + ("\n… (truncated)" if len(text) > 4000 else "")
                    call["label"] = (item.get("name") or user_message(ctx.root) or "")[:120]
                if len(body) > MAX_ITEM_BYTES:
                    call["error"] = f"the data is over the {MAX_ITEM_BYTES // 1_000_000} MB a check can receive"
                else:
                    if key not in item_index:
                        item_index[key] = items
                        files[f"items/{items}.json"] = body
                        size += len(body)
                        items += 1
                    call["call"] = len(plan)
                    plan.append([n, item_index[key]])
                calls.append(call)
    return {"files": files, "plan": plan, "calls": calls, "used": used, "left": postponed}


def _tar(files: dict[str, bytes], checks: list[int]) -> bytes:
    """The working directory as a tar, which the daemon unpacks as root with these owners.

    Every directory is root's, so a check cannot add, rename, unlink or replace anything in them:
    an output file stays the regular file it is here, and never becomes a FIFO or a link. Evaluator
    `n` can read its own code and the items, and write its own `out` and `done`; the reader can
    read those two through their group. Nobody else can do either."""
    out, now = io.BytesIO(), int(time.time())

    def add(tar, name: str, body: bytes | None, uid: int, gid: int, mode: int) -> None:
        entry = tarfile.TarInfo(name)
        entry.uid, entry.gid, entry.mode, entry.mtime = uid, gid, mode, now
        if body is None:
            entry.type = tarfile.DIRTYPE
        else:
            entry.size = len(body)
        tar.addfile(entry, io.BytesIO(body or b""))

    with tarfile.open(fileobj=out, mode="w") as tar:
        for name in ("run", "run/code", "run/calls", "run/items", "run/out", "run/done"):
            add(tar, name, None, 0, 0, 0o755)
        for name, body in files.items():
            folder, _, rest = name.partition("/")
            if folder in ("code", "calls"):
                add(tar, f"run/{name}", body, 0, _uid(int(rest.split(".")[0])), 0o640)
            else:
                add(tar, f"run/{name}", body, 0, 0, 0o644)
        for n in checks:
            for name in (f"run/out/{n}.jsonl", f"run/done/{n}"):
                add(tar, name, b"", _uid(n), _READ_UID, 0o640)
    return out.getvalue()


def _uid(check: int) -> int:
    return _FIRST_UID + check


def _exec(backend, ref: str, script: str, *, uid: int, workdir: str):
    """Run a shell command in the sandbox, for at most EXEC_TIMEOUT_S of the worker's time.

    The Docker SDK waits on an exec with no timeout at all, and the worker may have a single slot:
    a command that never ended stopped ingestion for every project until the container died. The
    thread left behind ends when its sandbox is destroyed, which every caller does on an error."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["result"] = backend.exec(
                ref, ["sh", "-c", script], user=f"{uid}:{uid}", workdir=workdir, env=_ENV
            )
        except BaseException as exc:  # noqa: BLE001 — carried to the caller below
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True, name="code-eval-exec")
    thread.start()
    thread.join(EXEC_TIMEOUT_S)
    if "error" in box:
        raise box["error"]
    if "result" not in box:
        raise SandboxError(f"the sandbox did not answer within {EXEC_TIMEOUT_S} s")
    return box["result"]


def _destroy(backend, ref: str) -> None:
    """Best effort: a daemon that does not answer must not stop the batch from being closed. The
    container ends at its lifetime cap in any case."""
    try:
        backend.destroy(ref)
    except Exception as exc:  # noqa: BLE001
        log.warning("code_eval_destroy_failed", ref=ref[:12], error=str(exc))


def launch(backend, batch_id: str, prepared: dict) -> str:
    """Create the sandbox and start every evaluator in it, detached. Returns its ref at once."""
    mine: dict[int, list[list[int]]] = {}
    for i, (n, item) in enumerate(prepared["plan"]):
        mine.setdefault(n, []).append([i, item])
    checks = sorted(mine)
    files = {**prepared["files"], "runner.py": _RUNNER.read_bytes()}
    for turn, (before, n) in enumerate(zip([None, *checks], checks, strict=False)):
        files[f"calls/{n}.json"] = json.dumps({
            "timeout": CALL_TIMEOUT_S, "budget": CHECK_BUDGET_S, "deadline": BATCH_DEADLINE_S,
            "after": before, "wait": turn * (CHECK_BUDGET_S + CALL_TIMEOUT_S + 1), "calls": mine[n],
        }).encode()
    ref = backend.create(sandbox_spec(batch_id))
    try:
        backend.put(ref, "/tmp", _tar(files, checks))
        for n in checks:
            # `done` is written by the shell, so it appears even when the runner itself was killed.
            started = _exec(
                backend, ref,
                f"(python3 -I -B {_DIR}/runner.py {_DIR} {n}; echo 1 > {_DIR}/done/{n})"
                " </dev/null >/dev/null 2>&1 &",
                uid=_uid(n), workdir=_DIR,
            )
            if started.exit_code != 0:
                raise SandboxError(f"the sandbox could not start the batch (exit {started.exit_code})")
    except Exception:
        _destroy(backend, ref)
        raise
    return ref


def poll(backend, ref: str, calls: list[dict], *, final: bool = False) -> dict[int, dict] | None:
    """`{call: outcome}` once every evaluator is done, else None. `final` takes whatever there is.

    Read with `head` inside the sandbox rather than `backend.get`: that asks the Docker daemon
    (root on the host) to follow a path in a machine that ran a stranger's code. Each line comes
    back with the number of the evaluator whose file it was in, and counts only for a call of
    that evaluator."""
    owner = {c["call"]: c["spec"] for c in calls if "call" in c}
    sizes: dict[int, int] = {}
    for n in owner.values():
        sizes[n] = sizes.get(n, 0) + MAX_RESULT_LINE
    ready = "" if final else "".join(f"test -s {_DIR}/done/{n} || exit 1; " for n in sizes)
    read = "; ".join(
        f"head -c {size} {_DIR}/out/{n}.jsonl | sed 's/^/{n} /'; echo" for n, size in sizes.items()
    )
    out = _exec(backend, ref, ready + read, uid=_READ_UID, workdir="/")
    if out.exit_code != 0 and not final:
        return None
    outcomes: dict[int, dict] = {}
    for line in out.output.split(b"\n"):
        n, _, text = line.partition(b" ")
        try:
            row = json.loads(text)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and type(i := row.get("i")) is int and n == str(owner.get(i)).encode():
            outcomes.setdefault(i, row)
    return outcomes


def finish(
    project_id: str, batch: dict, outcomes: dict[int, dict] | None, why: str = "",
    on_result: Callable[[dict], None] | None = None, on_row: Callable[[dict], None] | None = None,
    still_valid: Callable[[dict], list[str]] | None = None,
) -> dict[str, set[str]]:
    """Turn a batch's outcomes into scores, through the same code every other evaluator's results
    take (`evaluate_trace` / `evaluate_conversation`: stamping, writing, retraction, clustering,
    alerts). `outcomes=None` means the batch never ran: every call becomes an error saying `why`.
    `still_valid` is asked, right before a target is written, which of its evaluators may be.
    Returns `{trace or thread id: evaluators that ran}`. A draft writes nothing and emits rows."""
    from tracely.services.evaluation_service import EvaluationService

    specs, draft = batch["specs"], batch.get("draft")
    results: dict[tuple[int, int], list] = {}
    for call in batch["calls"]:
        spec = specs[call["spec"]]
        outcome = (outcomes or {}).get(call.get("call", -1))
        if error := call.get("error") or (why if outcomes is None else ""):
            result = code_error(spec["level"], error, call["span_id"])
        else:
            result = code_result(spec["level"], spec["config"], call["span_id"], outcome)
        results.setdefault((call["target"], call["spec"]), []).append(result)
        if draft and on_row:
            ms = outcome.get("ms") if isinstance(outcome, dict) else None
            target = batch["targets"][call["target"]]
            on_row({
                "trace_id": target.get("trace_id") or "", "thread_id": target["thread_id"],
                "span_id": call["span_id"], "label": call.get("label", ""), "item": call.get("item", ""),
                "verdict": result.verdict or "INFO",
                "value": result.value if result.data_type == "NUMERIC" else None,
                "comment": result.comment, "error": result.error,
                "ms": ms if isinstance(ms, int | float) and not isinstance(ms, bool) else None,
            })
    ran: dict[str, set[str]] = {}
    if draft:
        return ran
    svc = EvaluationService()
    for t, target in enumerate(batch["targets"]):
        ids = still_valid(target) if still_valid else target["ids"]
        done = [
            {**s, "config": {**s["config"], CFG_CODE_RESULTS: results.get((t, n), [])}}
            for n, s in enumerate(specs) if s["id"] in ids
        ]
        if not done:
            continue
        if target.get("trace_id"):
            out = svc.evaluate_trace(
                project_id, target["trace_id"], specs=done, on_result=on_result, skip_conversation=True
            )
            key = target["trace_id"]
        else:
            out = svc.evaluate_conversation(
                project_id, target["thread_id"], on_result, apply_targeting=False, specs=done
            )
            key = target["thread_id"]
        ran.setdefault(key, set()).update(out.get("ran") or ())
    return ran


def _specs(project_id: str, targets: list[dict]) -> list[dict]:
    """The enabled code evaluators these targets ask for, as they are defined NOW: one edited or
    switched off while it was queued runs as edited, or not at all. Unlike
    `load_enabled_evaluators` this raises when the database is down, so the batch is retried."""
    wanted = {i for t in targets for i in t["ids"]}
    with SyncSessionLocal() as s:
        specs = repositories.evaluator_enabled_specs(s, project_id)
    return [s for s in specs if s["kind"] == KIND and s["id"] in wanted]


def run_now(project_id: str, targets: list[dict], specs: list[dict]) -> dict[str, set[str]]:
    """Run these checks and wait. For the CI gate only, which holds the worker's slot anyway and
    grades a whole run's turns as one batch. What could not run comes back as an error, so the
    gate reports the conversation as not graded.

    It takes no slot: a slot's holder may need this very worker to finish, so waiting for one would
    deadlock. It runs one sandbox at a time, so the gates add at most one per worker process."""
    ran: dict[str, set[str]] = {}
    while targets:
        backend, ref, outcomes, why = get_backend(), "", None, UNAVAILABLE
        batch_id = secrets.token_hex(8)
        prepared = prepare(project_id, targets[:MAX_TARGETS], specs)
        batch = {"specs": specs, "targets": prepared["used"], "calls": prepared["calls"]}
        if backend is not None:
            try:
                if prepared["plan"]:
                    ref = launch(backend, batch_id, prepared)
                    deadline = time.monotonic() + BATCH_DEADLINE_S + 2 * CALL_TIMEOUT_S
                    while (outcomes := poll(backend, ref, batch["calls"])) is None:
                        if time.monotonic() > deadline:
                            outcomes = poll(backend, ref, batch["calls"], final=True)
                            break
                        time.sleep(0.2)
                else:
                    outcomes = {}
            except Exception as exc:  # noqa: BLE001 — a daemon that is down must read as "not graded"
                log.warning("code_eval_sandbox_failed", project_id=project_id, error=str(exc))
                outcomes, why = None, "the sandbox failed"
            finally:
                if ref:
                    _destroy(backend, ref)
        for key, names in finish(project_id, batch, outcomes, why).items():
            ran.setdefault(key, set()).update(names)
        targets = prepared["left"] + targets[MAX_TARGETS:]
    return ran


# ── the queue ───────────────────────────────────────────────────────────────
# Every key names the project, and a job id is only ever looked up under the caller's own project.

_TTL_S = 24 * 3600
_OUT_TTL_S = 900
_LOCK_TTL_S = _LIFETIME_S
_SLOT_TTL_S = _LIFETIME_S + 60  # longer than any sandbox lives, so a dead worker's slot comes back
_GATHER_S = 3  # how long an ingest batch waits for more items before it starts
_WAIT_S = 3  # how often a queue with no free slot asks again


def _key(part: str, project_id: str, job: str) -> str:
    return f"tracely:code:{part}:{project_id}:{job}"


def out_key(project_id: str, job: str) -> str:
    return _key("out", project_id, job)


def new_job() -> str:
    return secrets.token_hex(16)


# The slots. Each is one Redis key with an owner and an expiry, so taking one is atomic and a
# worker that dies gives it back.
# ponytail: a queue with no slot asks again every _WAIT_S; MAX_JOBS_PER_PROJECT bounds how many do.


def _take(name: str, limit: int, owner: str, ttl: int) -> bool:
    r = sync_redis()
    return any(r.set(f"tracely:code:slot:{name}:{i}", owner, nx=True, ex=ttl) for i in range(limit))


def _give(name: str, limit: int, owner: str) -> None:
    r = sync_redis()
    for i in range(limit):
        if r.get(key := f"tracely:code:slot:{name}:{i}") == owner.encode():
            r.delete(key)


def _take_sandbox(project_id: str, batch_id: str) -> bool:
    if not _take(f"project:{project_id}", MAX_SANDBOXES_PER_PROJECT, batch_id, _SLOT_TTL_S):
        return False
    if _take("all", MAX_SANDBOXES, batch_id, _SLOT_TTL_S):
        return True
    _give(f"project:{project_id}", MAX_SANDBOXES_PER_PROJECT, batch_id)
    return False


def _close(project_id: str, batch: dict) -> None:
    """Destroy a batch's sandbox and give its slots back."""
    if batch.get("ref") and (backend := get_backend()) is not None:
        _destroy(backend, batch["ref"])
    _give(f"project:{project_id}", MAX_SANDBOXES_PER_PROJECT, batch["id"])
    _give("all", MAX_SANDBOXES, batch["id"])


def enqueue(project_id: str, targets: list[dict], job: str = "", draft: dict | None = None) -> None:
    """Queue items and make sure a batch will pick them up. Raises when Redis is unreachable, so an
    ingest task retries instead of dropping the grade, and `TooManyRuns` for a job over the limit."""
    if not targets:
        return
    r = sync_redis()
    if job and not _take(f"job:{project_id}", MAX_JOBS_PER_PROJECT, job, _OUT_TTL_S):
        raise TooManyRuns(BUSY)
    pipe = r.pipeline()
    queue = _key("queue", project_id, job)
    pipe.rpush(queue, *(json.dumps(t) for t in targets))
    pipe.expire(queue, _TTL_S)
    if draft is not None:
        pipe.set(_key("draft", project_id, job), json.dumps(draft), ex=_OUT_TTL_S)
    pipe.execute()
    if job:
        _schedule_start(project_id, job, 0)
    else:
        _kick(project_id, job, _GATHER_S)


def _kick(project_id: str, job: str, delay: int) -> None:
    """Start this queue in `delay` seconds, unless that is already arranged: one start per window,
    not one per trace. The mark expires before the task runs, so an item queued after it, or the
    task itself, always arranges another."""
    if sync_redis().set(_key("kick", project_id, job), "1", nx=True, ex=delay):
        _schedule_start(project_id, job, delay + 0.5)


async def stream(project_id: str, job: str, timeout_s: float) -> AsyncIterator[dict]:
    """The API side of a job: its frames as they land. Ends with `{"type": "end"}`, or with
    `{"type": "timeout"}` when the worker is too busy; the batch itself still completes."""
    key, seen = out_key(project_id, job), 0
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            frames = await async_redis().lrange(key, seen, -1)
        except Exception as exc:  # noqa: BLE001 — a slow Redis answer: ask again
            log.warning("code_eval_stream_failed", error=str(exc))
            frames = []
        seen += len(frames)
        for raw in frames:
            frame = json.loads(raw)
            yield frame
            if frame.get("type") == "end":
                return
        await asyncio.sleep(0.3)
    yield {"type": "timeout"}


def _schedule_start(project_id: str, job: str, countdown: float) -> None:
    from tracely.workers.tasks import code_eval_start_task

    code_eval_start_task.apply_async((project_id, job), countdown=countdown)


def _schedule_collect(project_id: str, job: str, batch_id: str, polls: int) -> None:
    from tracely.workers.tasks import code_eval_collect_task

    code_eval_collect_task.apply_async(
        (project_id, job, batch_id, polls), countdown=min(0.5 * (polls + 1), 5)
    )


def start(project_id: str, job: str = "") -> dict:
    """Launch the next batch of this queue, unless one is already in flight (its `collect` starts
    the next). Returns as soon as the sandbox is running."""
    r = sync_redis()
    batch_id = secrets.token_hex(8)
    lock, held = _key("lock", project_id, job), _key("batch", project_id, job)
    queue = _key("queue", project_id, job)
    if not r.set(lock, batch_id, nx=True, ex=_LOCK_TTL_S):
        return {"skipped": "in flight"}
    if orphan := json.loads(r.get(held) or "null"):
        # Still recorded with no lock: the worker that had it died.
        return _retry_or_record(project_id, job, orphan, "the worker stopped while it was running")
    raw = r.lrange(queue, 0, MAX_TARGETS - 1)
    targets = [json.loads(t) for t in raw]
    if not targets:
        r.delete(lock)
        return {"skipped": "empty"}
    backend = get_backend()
    if backend is not None and not _take_sandbox(project_id, batch_id):
        r.delete(lock)
        _kick(project_id, job, _WAIT_S)
        return {"skipped": "no free sandbox"}
    draft = json.loads(r.get(_key("draft", project_id, job)) or "null")
    batch: dict[str, Any] = {
        "id": batch_id, "targets": targets, "specs": [], "calls": [], "draft": bool(draft), "ref": "",
    }
    pipe = r.pipeline()  # the items leave the queue and enter the record in one step
    pipe.set(held, json.dumps(batch), ex=_TTL_S)
    pipe.ltrim(queue, len(raw), -1)
    pipe.execute()

    try:
        batch["specs"] = [draft] if draft else _specs(project_id, targets)
        prepared = prepare(project_id, targets, batch["specs"], draft=bool(draft))
        batch.update(targets=prepared["used"], calls=prepared["calls"])
        if prepared["left"] and not draft:
            r.lpush(queue, *(json.dumps(t) for t in reversed(prepared["left"])))
        if backend is None:
            return _complete(project_id, job, batch, None, UNAVAILABLE)
        if not prepared["plan"]:
            return _complete(project_id, job, batch, {})
        batch["ref"] = launch(backend, batch_id, prepared)
    except Exception as exc:  # noqa: BLE001 — our failure, not the check's
        return _failed(project_id, job, batch, exc)
    batch["deadline"] = time.time() + BATCH_DEADLINE_S + 2 * CALL_TIMEOUT_S
    r.set(held, json.dumps(batch), ex=_TTL_S)
    _schedule_collect(project_id, job, batch_id, 0)
    return {"started": len(prepared["plan"])}


def collect(project_id: str, job: str, batch_id: str, polls: int = 0) -> dict:
    """Read a batch's results if it is done, else look again shortly."""
    r = sync_redis()
    batch = json.loads(r.get(_key("batch", project_id, job)) or "null")
    if not batch or batch["id"] != batch_id:
        return {"skipped": "superseded"}
    backend = get_backend()
    try:
        outcomes = poll(backend, batch["ref"], batch["calls"])
        if outcomes is None and time.time() > batch["deadline"]:
            outcomes = poll(backend, batch["ref"], batch["calls"], final=True)
        if outcomes is None:
            r.expire(_key("lock", project_id, job), _LOCK_TTL_S)
            _schedule_collect(project_id, job, batch_id, polls + 1)
            return {"waiting": polls + 1}
        return _complete(project_id, job, batch, outcomes)
    except Exception as exc:  # noqa: BLE001 — the sandbox or a store is gone, not the check's doing
        return _failed(project_id, job, batch, exc)


def _complete(
    project_id: str, job: str, batch: dict, outcomes: dict[int, dict] | None, why: str = ""
) -> dict:
    out: list[dict] = []
    ran_as = {s["id"]: s["revision"] for s in batch["specs"]} if not batch["draft"] else {}
    edited: list[dict] = []

    def still_valid(target: dict) -> list[str]:
        """Only what is still defined as it was when it ran. A deleted or switched-off check writes
        nothing: deleting a column and moving it to another level retract its scores, and nothing
        would ever clean up one written afterwards. An edited one runs again, as edited."""
        now = {s["id"]: s["revision"] for s in _specs(project_id, [target])}
        mine = [i for i in target["ids"] if i in ran_as and i in now]
        if changed := [i for i in mine if now[i] != ran_as[i]]:
            edited.append({**target, "ids": changed})
        return [i for i in mine if now[i] == ran_as[i]]

    finish(
        project_id, batch, outcomes, why,
        on_result=(lambda score: out.append({"type": "result", "score": score})) if job else None,
        on_row=lambda row: out.append({"type": "row", "row": row}),
        still_valid=still_valid,
    )
    if edited:
        sync_redis().rpush(_key("queue", project_id, job), *(json.dumps(t) for t in edited))
    _release(project_id, job, batch, out)
    return {"graded": len(batch["calls"])}


def _failed(project_id: str, job: str, batch: dict, exc: Exception) -> dict:
    """Something of ours broke. Ingest items get another try; when someone is waiting, every item
    becomes a visible error at once."""
    log.warning("code_eval_batch_failed", project_id=project_id, job=job, error=str(exc))
    if job:
        sync_redis().rpush(
            out_key(project_id, job), json.dumps({"type": "error", "detail": "the sandbox failed"})
        )
    return _retry_or_record(project_id, job, batch, "the sandbox failed", retry=not job, delay=30)


def _retry_or_record(
    project_id: str, job: str, batch: dict, why: str, *, retry: bool = True, delay: int = 0
) -> dict:
    """Close a batch that did not finish. Each target goes back to the queue until it has had
    MAX_ATTEMPTS; then it is recorded as an ERROR saying `why`. Either way the queue moves on."""
    r, held = sync_redis(), _key("batch", project_id, job)
    _close(project_id, batch)
    # A draft's request has its answer, or gave up long ago: there is nothing to record.
    tried = [] if batch["draft"] else [{**t, "n": t.get("n", 0) + 1} for t in batch["targets"]]
    again = [t for t in tried if retry and t["n"] < MAX_ATTEMPTS]
    spent = [t for t in tried if not (retry and t["n"] < MAX_ATTEMPTS)]
    batch = {**batch, "targets": spent, "specs": [], "calls": [], "ref": ""}
    pipe = r.pipeline()
    if again:
        pipe.rpush(_key("queue", project_id, job), *(json.dumps(t) for t in again))
    pipe.set(held, json.dumps(batch), ex=_TTL_S)
    pipe.execute()
    out: list[dict] = []
    try:
        _record_errors(project_id, spent, why, out if job else None)
    except Exception as exc:  # noqa: BLE001 — a store is down too: nothing can be recorded now
        if min(t["n"] for t in spent) < 2 * MAX_ATTEMPTS:
            # It stays recorded, so the next start finds it here again, one attempt older.
            log.warning("code_eval_errors_not_recorded", project_id=project_id, job=job, error=str(exc))
            r.delete(_key("lock", project_id, job))
            _kick(project_id, job, 30)
            return {"unrecorded": len(spent)}
        log.error("code_eval_batch_lost", project_id=project_id, job=job, targets=len(spent), error=str(exc))
    _release(project_id, job, batch, out, delay=delay if again else 0)
    return {"retrying": len(again), "errors": len(spent)}


def _record_errors(project_id: str, targets: list[dict], why: str, out: list[dict] | None) -> None:
    """One ERROR per item each target's checks would have been given. Nothing runs."""
    while targets:
        specs = _specs(project_id, targets)
        prepared = prepare(project_id, targets, specs)
        finish(
            project_id, {"specs": specs, "targets": prepared["used"], "calls": prepared["calls"]}, None, why,
            on_result=(lambda score: out.append({"type": "result", "score": score})) if out is not None else None,
        )
        targets = prepared["left"]


def _release(project_id: str, job: str, batch: dict, out: list[dict], delay: float = 0) -> None:
    """Destroy the sandbox, publish what a waiting request asked for, and start the next batch."""
    _close(project_id, batch)
    r = sync_redis()
    queue = _key("queue", project_id, job)
    # The lock goes before the queue is checked: an item added in between finds no lock, and one
    # added before is seen here.
    r.delete(_key("batch", project_id, job), _key("lock", project_id, job))
    more = bool(r.llen(queue)) and not batch.get("draft")
    if job:
        key = out_key(project_id, job)
        rows = [json.dumps(o) for o in out] + ([] if more else ['{"type": "end"}'])
        if rows:
            pipe = r.pipeline()
            pipe.rpush(key, *rows)
            pipe.expire(key, _OUT_TTL_S)
            pipe.execute()
        if not more:
            _give(f"job:{project_id}", MAX_JOBS_PER_PROJECT, job)
    if more:
        _schedule_start(project_id, job, delay)


def sweep() -> int:
    """Restart every queue that still holds items or an unfinished batch (beat). Normally a batch
    starts the next one; this is for a worker that died between the two."""
    r, waiting = sync_redis(), set()
    for part in ("queue", "batch"):
        for key in r.scan_iter(match=f"tracely:code:{part}:*"):
            waiting.add(tuple(key.decode().split(":")[3:5]))
    for project_id, job in waiting:
        _kick(project_id, job, 1)
    return len(waiting)
