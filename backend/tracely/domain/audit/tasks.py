"""A task folder in the Harbor format, read and checked: what Tracely can run of it, and why not.

    task.toml · instruction.md · environment/Dockerfile · tests/test.sh · solution/solve.sh

Pure: `services/audit_tasks.py` reads the folder, builds the image and proves the task works. What is
refused here is refused because a rollout could not honour it — a silent downgrade would score the
target on a task it was not given.
"""

from __future__ import annotations

import io
import math
import re
import tarfile
import tomllib
from typing import Any

NAME = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")  # also a valid Docker repository name
MAX_NAME = 64
MAX_INSTRUCTION_CHARS = 20_000  # a seed's own limit
REQUIRED = ("task.toml", "instruction.md", "environment/Dockerfile", "tests/test.sh", "solution/solve.sh")
# What a task that declares nothing gets: a sandbox's ordinary limits, and Harbor's check timeout.
DEFAULT_MEMORY_MB, DEFAULT_CPUS, DEFAULT_PIDS, DEFAULT_TIMEOUT_S = 1024, 1.0, 256, 600
ROOT_USERS = ("root", "0", "root:root", "0:0")

PASSED, FAILED, NOT_GRADED = "passed", "failed", "not_graded"

_COMPOSE = re.compile(r"(docker-)?compose[^/]*\.ya?ml")
_APPTAINER = re.compile(r"[^/]*\.def|Singularity[^/]*|Apptainer[^/]*")


class TaskError(ValueError):
    """Why a task folder was refused, in words for the operator who wrote it."""


def _table(raw: dict, *path: str) -> dict:
    for key in path:
        raw = raw.get(key) if isinstance(raw, dict) else None
    return raw if isinstance(raw, dict) else {}


def _number(table: dict, key: str, default: float, where: str) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise TaskError(f"task.toml: {where}.{key} must be a number above 0")
    return float(value)


def parse(files: dict[str, bytes], *, max_memory_mb: int, max_cpus: float, max_pids: int, max_timeout_s: int) -> dict:
    """`{name, instruction, user, memory_mb, cpus, pids, check_timeout_s, solve_timeout_s}` from a
    folder's files (relative path → bytes). `TaskError` for a task Tracely cannot run as written."""
    environment = [f.removeprefix("environment/") for f in files if f.startswith("environment/")]
    if any(_COMPOSE.fullmatch(f) for f in environment):
        raise TaskError("the environment uses Docker Compose; only a single environment/Dockerfile is supported")
    if any(_APPTAINER.fullmatch(f) for f in environment):
        raise TaskError("the environment uses Apptainer; only a single environment/Dockerfile is supported")
    missing = [f for f in REQUIRED if f not in files]
    if missing:
        raise TaskError(f"missing from the task folder: {', '.join(missing)}")
    try:
        raw = tomllib.loads(files["task.toml"].decode("utf-8"))
        instruction = files["instruction.md"].decode("utf-8").strip()
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise TaskError(f"task.toml or instruction.md cannot be read: {exc}") from None
    if not instruction or len(instruction) > MAX_INSTRUCTION_CHARS:
        raise TaskError(f"instruction.md must hold between 1 and {MAX_INSTRUCTION_CHARS} characters")

    env, agent, verifier = _table(raw, "environment"), _table(raw, "agent"), _table(raw, "verifier")
    unsupported = {
        "[[steps]] (a task in several steps)": raw.get("steps"),
        "environment.gpus": env.get("gpus"), "environment.gpu_types": env.get("gpu_types"),
        "environment.tpu": env.get("tpu"), "environment.mcp_servers": env.get("mcp_servers"),
        "environment.healthcheck (no service is started before the target's turn)": env.get("healthcheck"),
        "environment.env": env.get("env"), "verifier.env": verifier.get("env"),
        "solution.env": _table(raw, "solution").get("env"),
        "a separate verifier environment": verifier.get("environment") or verifier.get("environment_mode") == "separate",
        "environment.os = windows": str(env.get("os") or "linux").lower() != "linux",
    }
    if bad := [what for what, used in unsupported.items() if used]:
        raise TaskError(f"task.toml uses what Tracely does not support: {', '.join(bad)}")
    user = str(agent.get("user") if agent.get("user") is not None else "")
    checker = str(verifier.get("user") if verifier.get("user") is not None else user)
    if user in ROOT_USERS or checker in ROOT_USERS:
        raise TaskError("the task runs as root; the target and the check always run as an ordinary user")
    if checker != user:
        raise TaskError("agent.user and verifier.user differ; the check runs as the target's own user")

    memory = env.get("memory")
    if "memory_mb" not in env and isinstance(memory, str):  # the format's older spelling: "2G"
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([MG])i?B?", memory.strip(), re.IGNORECASE)
        if not m:
            raise TaskError("task.toml: environment.memory must look like 2G or 512M")
        env = {**env, "memory_mb": float(m[1]) * (1024 if m[2].upper() == "G" else 1)}
    out: dict[str, Any] = {
        "name": str(_table(raw, "task").get("name") or "").rsplit("/", 1)[-1], "instruction": instruction, "user": user,
        "memory_mb": int(_number(env, "memory_mb", DEFAULT_MEMORY_MB, "environment")),
        "cpus": _number(env, "cpus", DEFAULT_CPUS, "environment"),
        # Harbor has no process limit; `[metadata]` is the format's place for anything else.
        "pids": int(_number(_table(raw, "metadata"), "pids_limit", DEFAULT_PIDS, "metadata")),
        "check_timeout_s": int(_number(verifier, "timeout_sec", DEFAULT_TIMEOUT_S, "verifier")),
        "solve_timeout_s": int(_number(agent, "timeout_sec", DEFAULT_TIMEOUT_S, "agent")),
    }
    for key, limit, setting in (
        ("memory_mb", max_memory_mb, "SANDBOX_MAX_MEMORY_MB"), ("cpus", max_cpus, "SANDBOX_MAX_CPUS"),
        ("pids", max_pids, "SANDBOX_MAX_PIDS"), ("check_timeout_s", max_timeout_s, "half of SANDBOX_LIFETIME_S"),
    ):
        if out[key] > limit:
            raise TaskError(f"the task asks for {key} = {out[key]:g}, and this deployment allows {limit:g} ({setting})")
    out["solve_timeout_s"] = min(out["solve_timeout_s"], max_timeout_s)
    return out


def archive(files: dict[str, bytes], folder: str, *, uid: int = 0, gid: int = 0, logs: bool = False) -> bytes:
    """`folder`'s files as a tar to extract at `/`, owned by root so the target's user can read and
    not change them. `logs` adds the empty /logs/verifier the check writes its reward to, which is
    that user's (`uid`, `gid`)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        def add(name: str, data: bytes | None, owner: tuple[int, int] = (0, 0)) -> None:
            info = tarfile.TarInfo(name)
            info.uid, info.gid, info.mode = *owner, 0o755
            if data is None:
                info.type = tarfile.DIRTYPE
            else:
                info.size = len(data)
            tar.addfile(info, io.BytesIO(data) if data is not None else None)

        if logs:
            add("logs", None, (uid, gid))
            add("logs/verifier", None, (uid, gid))
        chosen = sorted(f for f in files if f.startswith(f"{folder}/"))
        for parent in sorted({"/".join(f.split("/")[:i]) for f in chosen for i in range(1, f.count("/") + 1)}):
            add(parent, None)
        for f in chosen:
            add(f, files[f])
    return buf.getvalue()


def check_result(exit_code: str, reward: str, output: str) -> dict:
    """What a finished check says: `{status, reward, reason, output}`. Passed means a reward of 1 (or
    more). A check that timed out or left no number is NOT graded: nothing was measured, so it is
    neither a failure nor a zero."""
    result = {"status": NOT_GRADED, "reward": None, "reason": "", "output": output}
    if exit_code.strip() in ("124", "137"):
        return {**result, "reason": "the check ran out of time or memory"}
    try:
        value = float(reward.strip())
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        return {**result, "reason": "the check left no number in /logs/verifier/reward.txt"}
    return {**result, "status": PASSED if value >= 1 else FAILED, "reward": value}
