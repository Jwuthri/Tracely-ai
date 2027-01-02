"""Runs code evaluators: customer-written Python, always inside a throwaway sandbox.

The function never runs in the worker or the API. A batch of pending items from ONE project is
copied into a fresh container with no network, no mounts and none of our environment; the runner
there (`infrastructure/sandbox/code_runner.py`) forks once per call; the container is destroyed
when its results are read. It is never reused and never holds two projects' data.

The worker usually has one slot, so nothing here waits for a check to finish:

    evaluate_trace / the thread pass  ──► enqueue()          a Redis list per project
    tracely.code_eval_start           ──► start()            build the batch, launch, return
    tracely.code_eval_collect         ──► collect()          poll, then write the scores

The CI gate is the exception. It already owns the slot and must read the scores it asked for, so it
calls `run_now()`, which does the same three steps in place.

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

# ── limits ──────────────────────────────────────────────────────────────────
CALL_TIMEOUT_S = 5
CHECK_BUDGET_S = 60  # one evaluator's share of a batch, so a slow one cannot starve the others
BATCH_DEADLINE_S = 240
MAX_TARGETS = 50
MAX_CALLS = 2000
MAX_ITEM_BYTES = 2_000_000
MAX_BATCH_BYTES = 16_000_000
MAX_OUTPUT_BYTES = 10_000_000
MAX_ATTEMPTS = 3  # for OUR failures (a daemon hiccup); a check that fails is never retried
TEST_ITEMS = 8
TEST_ITEMS_PER_TARGET = 3
# The container outlives the batch so that a worker busy with something else can still read it.
_LIFETIME_S = 900

_DIR = "/tmp/run"
_CHECK_USER = "1000:1000"
# The results are read by another uid, one no check runs as, so a check cannot tamper with the
# reading process. It is the uid the container's own `sleep` has.
_READ_USER = "65534:65534"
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
    """Read the targets and lay out the batch: `{files, calls, used, left}`.

    `calls[i]` says what the runner's call `i` is about. One that cannot be sent (too large)
    carries its own error instead. `left` is the targets that did not fit, for the next batch."""
    from tracely.infrastructure.spans import TraceReader

    reader = reader or TraceReader()
    files: dict[str, bytes] = {f"code/{n}.py": s["config"]["code"].encode() for n, s in enumerate(specs)}
    plan: list[list[int]] = []
    calls: list[dict] = []
    size = items = 0
    used: list[dict] = []
    for position, target in enumerate(targets):
        if used and (len(plan) >= (TEST_ITEMS if draft else MAX_CALLS) or size >= MAX_BATCH_BYTES):
            return {"files": files, "plan": plan, "calls": calls, "used": used, "left": targets[position:]}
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
    return {"files": files, "plan": plan, "calls": calls, "used": used, "left": []}


def _tar(files: dict[str, bytes]) -> bytes:
    """The working directory as a tar. Only the directory belongs to the check's user: the runner
    writes its output there, and the inputs stay ours."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name in ("run", "run/code", "run/items"):
            entry = tarfile.TarInfo(name)
            entry.type, entry.mode, entry.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
            entry.uid = entry.gid = 1000 if name == "run" else 0
            tar.addfile(entry)
        for name, body in files.items():
            entry = tarfile.TarInfo(f"run/{name}")
            entry.size, entry.mode, entry.mtime = len(body), 0o644, int(time.time())
            tar.addfile(entry, io.BytesIO(body))
    return out.getvalue()


def launch(backend, batch_id: str, prepared: dict) -> str:
    """Create the sandbox and start the batch in it, detached. Returns its ref at once."""
    plan = {
        "timeout": CALL_TIMEOUT_S, "budget": CHECK_BUDGET_S, "deadline": BATCH_DEADLINE_S,
        "calls": prepared["plan"],
    }
    files = {**prepared["files"], "calls.json": json.dumps(plan).encode(), "runner.py": _RUNNER.read_bytes()}
    ref = backend.create(sandbox_spec(batch_id))
    try:
        backend.put(ref, "/tmp", _tar(files))
        # `done` is written by the shell, so it appears even when the runner itself was killed.
        started = backend.exec(
            ref,
            ["sh", "-c", f"(python3 -I -B {_DIR}/runner.py {_DIR}; touch {_DIR}/done) </dev/null >/dev/null 2>&1 &"],
            user=_CHECK_USER, workdir=_DIR, env=_ENV,
        )
        if started.exit_code != 0:
            raise SandboxError(f"the sandbox could not start the batch (exit {started.exit_code})")
    except Exception:
        backend.destroy(ref)
        raise
    return ref


def poll(backend, ref: str, *, final: bool = False) -> dict[int, dict] | None:
    """`{call: outcome}` once the batch is done, else None. `final` takes whatever there is.

    Read with `head` inside the sandbox rather than `backend.get`: that asks the Docker daemon
    (root on the host) to follow a path the check's user can replace with a link."""
    ready = "true" if final else f"test -f {_DIR}/done"
    out = backend.exec(
        ref, ["sh", "-c", f"{ready} && exec head -c {MAX_OUTPUT_BYTES} {_DIR}/results.jsonl"],
        user=_READ_USER, workdir="/", env=_ENV,
    )
    if out.exit_code != 0 and not final:
        return None
    outcomes: dict[int, dict] = {}
    for line in out.output[:MAX_OUTPUT_BYTES].splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and type(row.get("i")) is int:
            outcomes.setdefault(row["i"], row)
    return outcomes


def finish(
    project_id: str, batch: dict, outcomes: dict[int, dict] | None, why: str = "",
    on_result: Callable[[dict], None] | None = None, on_row: Callable[[dict], None] | None = None,
) -> dict[str, set[str]]:
    """Turn a batch's outcomes into scores, through the same code every other evaluator's results
    take (`evaluate_trace` / `evaluate_conversation`: stamping, writing, retraction, clustering,
    alerts). `outcomes=None` means the batch never ran: every call becomes an error saying `why`.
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
        done = [
            {**s, "config": {**s["config"], CFG_CODE_RESULTS: results.get((t, n), [])}}
            for n, s in enumerate(specs) if s["id"] in target["ids"]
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
    gate reports the conversation as not graded."""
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
                    while (outcomes := poll(backend, ref)) is None:
                        if time.monotonic() > deadline:
                            outcomes = poll(backend, ref, final=True)
                            break
                        time.sleep(0.2)
                else:
                    outcomes = {}
            except Exception as exc:  # noqa: BLE001 — a daemon that is down must read as "not graded"
                log.warning("code_eval_sandbox_failed", project_id=project_id, error=str(exc))
                outcomes, why = None, "the sandbox failed"
            finally:
                if ref:
                    backend.destroy(ref)
        for key, names in finish(project_id, batch, outcomes, why).items():
            ran.setdefault(key, set()).update(names)
        targets = prepared["left"] + targets[MAX_TARGETS:]
    return ran


# ── the queue ───────────────────────────────────────────────────────────────
# Every key names the project, and a job id is only ever looked up under the caller's own project.

_TTL_S = 24 * 3600
_OUT_TTL_S = 900
_LOCK_TTL_S = _LIFETIME_S
_GATHER_S = 3  # how long an ingest batch waits for more items before it starts


def _key(part: str, project_id: str, job: str) -> str:
    return f"tracely:code:{part}:{project_id}:{job}"


def out_key(project_id: str, job: str) -> str:
    return _key("out", project_id, job)


def new_job() -> str:
    return secrets.token_hex(16)


def enqueue(project_id: str, targets: list[dict], job: str = "", draft: dict | None = None) -> None:
    """Queue items and make sure a batch will pick them up. Raises when Redis is unreachable, so an
    ingest task retries instead of dropping the grade."""
    if not targets:
        return
    r = sync_redis()
    pipe = r.pipeline()
    queue = _key("queue", project_id, job)
    pipe.rpush(queue, *(json.dumps(t) for t in targets))
    pipe.expire(queue, _TTL_S)
    if draft is not None:
        pipe.set(_key("draft", project_id, job), json.dumps(draft), ex=_OUT_TTL_S)
    pipe.execute()
    # One start task per gathering window, not one per trace. The mark expires no later than the
    # task runs, so an item queued after it always schedules another.
    if job or r.set(_key("kick", project_id, job), "1", nx=True, ex=_GATHER_S):
        _schedule_start(project_id, job, 0 if job else _GATHER_S)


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
    # A batch that is still recorded was orphaned by a worker that died: its items go first.
    orphan = json.loads(r.get(held) or "null")
    raw = [] if orphan else r.lrange(queue, 0, MAX_TARGETS - 1)
    targets = _again(orphan["targets"]) if orphan else [json.loads(t) for t in raw]
    if not targets:
        r.delete(lock, held)
        return {"skipped": "empty"}
    draft = json.loads(r.get(_key("draft", project_id, job)) or "null")
    batch: dict[str, Any] = {
        "id": batch_id, "targets": targets, "specs": [], "calls": [], "draft": bool(draft), "ref": "",
    }
    pipe = r.pipeline()  # the items leave the queue and enter the record in one step
    pipe.set(held, json.dumps(batch), ex=_TTL_S)
    pipe.ltrim(queue, len(raw), -1)
    pipe.execute()

    backend = get_backend()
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


def _again(targets: list[dict]) -> list[dict]:
    """The targets that may have another try after a failure of ours."""
    tried = [{**t, "n": t.get("n", 0) + 1} for t in targets]
    return [t for t in tried if t["n"] < MAX_ATTEMPTS]


def collect(project_id: str, job: str, batch_id: str, polls: int = 0) -> dict:
    """Read a batch's results if it is done, else look again shortly."""
    r = sync_redis()
    batch = json.loads(r.get(_key("batch", project_id, job)) or "null")
    if not batch or batch["id"] != batch_id:
        return {"skipped": "superseded"}
    backend = get_backend()
    try:
        outcomes = poll(backend, batch["ref"])
        if outcomes is None and time.time() > batch["deadline"]:
            outcomes = poll(backend, batch["ref"], final=True)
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
    if not batch["draft"]:
        # Deleting a column retracts its scores, so one deleted while its batch ran must not
        # write new ones: nothing would ever clean them up.
        live = {s["id"] for s in _specs(project_id, batch["targets"])}
        batch["targets"] = [{**t, "ids": [i for i in t["ids"] if i in live]} for t in batch["targets"]]
    finish(
        project_id, batch, outcomes, why,
        on_result=(lambda score: out.append({"type": "result", "score": score})) if job else None,
        on_row=lambda row: out.append({"type": "row", "row": row}),
    )
    _release(project_id, job, batch, out)
    return {"graded": len(batch["calls"])}


def _failed(project_id: str, job: str, batch: dict, exc: Exception) -> dict:
    """Something of ours broke. Ingest items go back for another try; once they have had
    `MAX_ATTEMPTS`, or when someone is waiting, every item becomes a visible error instead."""
    log.warning("code_eval_batch_failed", project_id=project_id, job=job, error=str(exc))
    retry = [] if job else _again(batch["targets"])
    if retry:
        sync_redis().rpush(_key("queue", project_id, job), *(json.dumps(t) for t in retry))
        _release(project_id, job, batch, [], delay=30)
        return {"retrying": len(retry)}
    if job:
        sync_redis().rpush(
            out_key(project_id, job), json.dumps({"type": "error", "detail": "the sandbox failed"})
        )
    try:
        return _complete(project_id, job, batch, None, "the sandbox failed")
    except Exception as again_exc:  # noqa: BLE001 — the store is down too: nothing can be recorded
        log.error("code_eval_batch_lost", project_id=project_id, job=job, error=str(again_exc))
        _release(project_id, job, batch, [])
        return {"lost": len(batch["targets"])}


def _release(project_id: str, job: str, batch: dict, out: list[dict], delay: float = 0) -> None:
    """Destroy the sandbox, publish what a waiting request asked for, and start the next batch."""
    if batch.get("ref") and (backend := get_backend()) is not None:
        backend.destroy(batch["ref"])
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
    if more:
        _schedule_start(project_id, job, delay)


def sweep() -> int:
    """Restart every ingest queue that still holds items or an unfinished batch (beat). Normally a
    batch starts the next one; this is for a worker that died between the two."""
    r, kicked = sync_redis(), set()
    for part in ("queue", "batch"):
        for key in r.scan_iter(match=f"tracely:code:{part}:*:"):
            kicked.add(key.decode().split(":")[3])
    for project_id in kicked:
        _schedule_start(project_id, "", 0)
    return len(kicked)
