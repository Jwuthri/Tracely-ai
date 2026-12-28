"""One disposable, interactive desktop per person per workspace. Worker only."""

import base64
import hashlib
import json
import secrets
from contextlib import nullcontext
from pathlib import Path

from redis import Redis
from redis.exceptions import LockError

from tracely.config import settings
from tracely.infrastructure.sandbox import SandboxError, SandboxGone, get_backend
from tracely.services.sandbox_session import SandboxSession


def live_fragment(machine: SandboxSession, command: dict) -> dict:
    """Serve bounded, read-only media from an already authorized sandbox."""
    generation = machine.record.get("stream")
    if not generation:
        return {"fallback": True}
    after = command.get("after", -1) if command.get("generation") == generation else -1
    script = Path(__file__).with_name("desktop_capture.py").read_text()
    result = machine._exec(
        [
            "bash",
            "-c",
            'set -o pipefail; timeout -k 1 3 python3 -I -c "$1" fragment "$2" 2>/dev/null | head -c 1057000',
            "stream",
            script,
            str(after),
        ]
    )
    if result.exit_code:
        return {"fallback": True}
    if not result.output:
        return {"generation": generation}
    header, _, payload = result.output.partition(b"\n")
    fields = header.split()
    if len(fields) != 2 or not all(x.isdigit() and len(x) <= 9 for x in fields):
        return {"fallback": True}
    sequence, size = map(int, fields)
    init, segment = payload[:size], payload[size:]
    if (
        sequence <= after
        or size > 8192
        or init[4:8] != b"ftyp"
        or len(segment) > 1048576
        or b"moof" not in segment[:512]
    ):
        return {"fallback": True}
    return {
        "generation": generation,
        "sequence": sequence,
        "init": base64.b64encode(init).decode(),
        "segment": base64.b64encode(segment).decode(),
    }


def observe_rollout(backend, project: str, rollout_id: str, stream: dict | None = None) -> dict:
    """Only read an already running display. Never let a viewer supply a container reference."""
    from tracely.infrastructure.db import repositories
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.infrastructure.db.models import AuditRun

    unavailable = {"error": "No active desktop for this rollout."}
    with SyncSessionLocal() as db:
        row = repositories.audit_rollout_get(db, project, rollout_id)
        if not row or row.phase == "DONE" or not (row.sandbox or {}).get("ref"):
            return unavailable
        run = db.get(AuditRun, row.run_id)
        if not run or "computer" not in run.config.get("environment", {}).get("packs", []):
            return unavailable
        machine = SandboxSession(
            backend, project_id=project, rollout_id=rollout_id, record=row.sandbox, desktop=True
        )
    try:
        if stream:
            return live_fragment(machine, stream)
        frame = machine.computer({}, machine.home, observe=True)
    except SandboxError:
        return unavailable
    return {"png": base64.b64encode(frame.file[0]).decode()} if frame.file else unavailable


def desktop_request(project: str, user: str | None, command: dict) -> dict:
    backend = get_backend()
    if not backend:
        return {"error": "Sandbox worker is not configured."}
    streaming = command["op"] == "stream"
    if streaming and command.get("rollout"):
        return observe_rollout(backend, project, command["rollout"], command)
    if command["op"] == "observe":
        return observe_rollout(backend, project, command["rollout"])
    scope = hashlib.sha256(json.dumps([settings.sandbox_owner, project, user]).encode()).hexdigest()
    key = f"desktop:{scope}"
    with Redis.from_url(settings.redis_url, decode_responses=True) as cache:
        try:
            with (
                nullcontext()
                if streaming
                else cache.lock(key + ":lock", timeout=60, blocking_timeout=2)
            ):
                current = json.loads(cache.get(key) or "{}")
                start = command["op"] == "start"
                if not start and (not current or current["id"] != command.get("session")):
                    return {"error": "Desktop expired. Start a new session.", "expired": True}
                if start and not current:
                    current = {"id": secrets.token_hex(16), "network": command["network"]}
                machine = SandboxSession(
                    backend,
                    project_id=project,
                    rollout_id="desktop-" + current["id"],
                    record=current,
                    network=current["network"],
                    desktop=True,
                )
                if streaming:
                    return live_fragment(machine, command)
                if command["op"] == "stop":
                    machine.destroy()
                    cache.delete(key)
                    return {"stopped": True}
                if not current.get("ref"):
                    machine.ensure()
                    cache.set(key, json.dumps(machine.record), ex=settings.sandbox_lifetime_s)
                try:
                    result = machine.computer(
                        {"action": "screenshot"} if start else command["input"],
                        machine.home,
                        capture=start or command.get("frame", True),
                    )
                except SandboxGone:
                    cache.delete(key)
                    return {"error": "Desktop expired. Start a new session.", "expired": True}
                if not result.file and result.status == "success" and not start:
                    return {"ok": True}
                if not result.file:
                    if start:
                        machine.destroy()
                        cache.delete(key)
                    return {"error": result.content}
                return {
                    "session": current["id"],
                    "network": current["network"],
                    "png": base64.b64encode(result.file[0]).decode(),
                }
        except LockError:
            return {"error": "Desktop is busy. Try again shortly."}
        except SandboxError:
            return {"error": "Could not reach the sandbox. Check the worker and desktop image."}
