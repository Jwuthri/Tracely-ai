"""Runs one evaluator's share of a batch of customer-written checks INSIDE a sandbox. Never import it to run a check.

`services/code_eval_service.py` copies this file's text into a fresh, network-less container and
starts it there with `python3 -I -B`, once per evaluator and each time as a different uid. It is standard library only and knows nothing of Tracely.

Every call gets its own forked process, so a check that loops, crashes, exhausts its memory or
leaves module state behind costs that one call and nothing else. The limits below protect the batch
from a bad check; what protects Tracely from a hostile one is the container around it. The worker
reads what this writes as untrusted input.

Layout of the working directory, for evaluator `n`: `calls/<n>.json`, `code/<n>.py` and the shared
`items/<i>.json` in; `out/<n>.jsonl` out: one `{"i": call, "ms": elapsed, "r": json text}` or
`{"i", "ms", "e": message}` per call. The evaluators of a batch take turns: each waits for the one
before it to have its `done/<n>` written. Every directory is root's, so no uid can add, rename or
replace a file there; the two output files already exist and only their own uid can write them.
"""

import json
import os
import resource
import select
import signal
import sys
import time

# Imported before the fork so that a check importing them pays nothing.
import collections  # noqa: F401
import datetime  # noqa: F401
import difflib  # noqa: F401
import math  # noqa: F401
import re  # noqa: F401
import statistics  # noqa: F401

RESULT_BYTES = 4096
CHILD_MEMORY = 256 * 1024 * 1024


def _limit(timeout):
    cap = resource.setrlimit
    cap(resource.RLIMIT_CORE, (0, 0))
    cap(resource.RLIMIT_CPU, (int(timeout) + 1, int(timeout) + 1))
    cap(resource.RLIMIT_FSIZE, (0, 0))  # no file it opens can hold a byte
    cap(resource.RLIMIT_NOFILE, (32, 32))
    try:
        cap(resource.RLIMIT_AS, (CHILD_MEMORY, CHILD_MEMORY))
        cap(resource.RLIMIT_NPROC, (0, 0))  # no subprocess, no thread, nothing left behind
    except (ValueError, OSError):
        if sys.platform == "linux":  # macOS refuses both; only the unit tests run there
            raise


def _describe(exc):
    """`ValueError: boom (line 4)`: the customer's own line, never one of ours."""
    line = exc.lineno if isinstance(exc, SyntaxError) else None
    tb = exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<check>":
            line = tb.tb_lineno
        tb = tb.tb_next
    text = exc.msg if isinstance(exc, SyntaxError) else str(exc)
    where = f" (line {line})" if line else ""
    return f"{type(exc).__name__}: {text[:300]}{where}"


def _child(out, code_path, item_path, timeout):
    """Run one check and write one JSON object to `out`. Never returns."""
    try:
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        with open(code_path, encoding="utf-8") as f:
            source = f.read()
        with open(item_path, encoding="utf-8") as f:
            item = json.load(f)
        _limit(timeout)
        scope = {"__name__": "check"}
        exec(compile(source, "<check>", "exec"), scope)
        check = scope.get("evaluate")
        if not callable(check):
            raise TypeError("the code does not define a function named evaluate")
        value = check(item)
        try:
            reply = {"r": json.dumps(value)}
        except (TypeError, ValueError):
            reply = {"e": f"evaluate returned {type(value).__name__}, which is not plain data"}
    except MemoryError:
        reply = {"e": "MemoryError: the check used too much memory"}
    except BaseException as exc:  # SystemExit and KeyboardInterrupt are the check's doing too
        reply = {"e": _describe(exc)}
    data = json.dumps(reply).encode()
    if len(data) > RESULT_BYTES:
        data = json.dumps({"e": "evaluate returned more than 4 KB"}).encode()
    os.write(out, data)
    os._exit(0)


def _call(code_path, item_path, timeout):
    """One check in its own process: `{"r": …}` or `{"e": …}`. Bounded by `timeout` seconds."""
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read)
        try:
            _child(write, code_path, item_path, timeout)
        finally:
            os._exit(1)  # whatever went wrong, a child must never go on to run the parent's loop
    os.close(write)
    end = time.monotonic() + timeout
    data = b""
    timed_out = False
    try:
        while len(data) <= RESULT_BYTES:
            left = end - time.monotonic()
            if left <= 0 or not select.select([read], [], [], left)[0]:
                timed_out = True
                break
            chunk = os.read(read, RESULT_BYTES + 1 - len(data))
            if not chunk:
                break
            data += chunk
    finally:
        os.close(read)
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    if timed_out:
        return {"e": f"timed out after {timeout:g} s"}
    try:
        reply = json.loads(data)
        if isinstance(reply, dict) and (isinstance(reply.get("r"), str) or isinstance(reply.get("e"), str)):
            return reply
    except ValueError:
        pass
    return {"e": "the check crashed or ran out of memory before it returned"}


def _wait_for_turn(root, after, until):
    """Evaluators share one CPU, so they run one at a time or they would time each other out. One
    that killed its own processes never says it is done, so the wait ends when it must be."""
    while after is not None and time.monotonic() < until:
        if os.stat(os.path.join(root, "done", str(after))).st_size:
            return
        time.sleep(0.02)


def main(root, n):
    started = time.monotonic()
    with open(os.path.join(root, "calls", f"{n}.json"), encoding="utf-8") as f:
        plan = json.load(f)
    _wait_for_turn(root, plan["after"], started + plan["wait"])
    spent = 0.0  # one slow evaluator must not use up the others' time
    with open(os.path.join(root, "out", f"{n}.jsonl"), "w", encoding="utf-8") as out:
        for i, item in plan["calls"]:
            begin = time.monotonic()
            if begin - started > plan["deadline"]:
                reply = {"e": "not run: this batch of checks ran out of time"}
            elif spent > plan["budget"]:
                reply = {"e": f"not run: this check used its {plan['budget']:g} s for the batch"}
            else:
                reply = _call(
                    os.path.join(root, "code", f"{n}.py"),
                    os.path.join(root, "items", f"{item}.json"),
                    plan["timeout"],
                )
            took = time.monotonic() - begin
            spent += took
            out.write(json.dumps({"i": i, "ms": round(took * 1000, 1), **reply}) + "\n")
            out.flush()


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
