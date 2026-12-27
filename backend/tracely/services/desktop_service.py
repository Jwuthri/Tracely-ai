"""One disposable, interactive desktop per person per workspace. Worker only."""

import base64
import hashlib
import json
import secrets

from redis import Redis
from redis.exceptions import LockError

from tracely.config import settings
from tracely.infrastructure.sandbox import SandboxError, SandboxGone, get_backend
from tracely.services.sandbox_session import SandboxSession


def observe_rollout(backend, project: str, rollout_id: str) -> dict:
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
        frame = machine.computer({}, machine.home, observe=True)
    except SandboxError:
        return unavailable
    return {"png": base64.b64encode(frame.file[0]).decode()} if frame.file else unavailable


def desktop_request(project: str, user: str | None, command: dict) -> dict:
    backend = get_backend()
    if not backend:
        return {"error": "Sandbox worker is not configured."}
    if command["op"] == "observe":
        return observe_rollout(backend, project, command["rollout"])
    scope = hashlib.sha256(json.dumps([settings.sandbox_owner, project, user]).encode()).hexdigest()
    key = f"desktop:{scope}"
    with Redis.from_url(settings.redis_url, decode_responses=True) as cache:
        try:
            with cache.lock(key + ":lock", timeout=60, blocking_timeout=2):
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
                if command["op"] == "stop":
                    machine.destroy()
                    cache.delete(key)
                    return {"stopped": True}
                if not current.get("ref"):
                    machine.ensure()
                    cache.set(key, json.dumps(machine.record), ex=settings.sandbox_lifetime_s)
                try:
                    result = machine.computer(
                        {"action": "screenshot"} if start else command["input"], machine.home
                    )
                except SandboxGone:
                    cache.delete(key)
                    return {"error": "Desktop expired. Start a new session.", "expired": True}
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
