"""Sandboxes as sibling containers on the worker's Docker daemon.

For local development and single-host self-hosting (compose, Coolify). It needs the daemon's
socket, which makes the worker root-equivalent on the host — acceptable where the operator and
the host are the same party, never on a multi-tenant deployment (`config.py` refuses to boot
that combination). The hosted backend is the answer there.

The container is as inert as Docker can make one: **no network at all**, every capability
dropped, no privilege escalation, a non-root user, bounded memory, CPU and process count, no
bind mounts — and a main process that is nothing but `sleep <lifetime>` with auto-remove, so a
sandbox outlives a crashed Tracely by at most its lifetime with nobody having to reap it.
"""

from __future__ import annotations

import dataclasses
import socket
from typing import Any

from tracely.infrastructure.sandbox.base import (
    LABEL_OWNER,
    LABEL_ROLLOUT,
    ExecResult,
    SandboxError,
    SandboxGone,
    SandboxSpec,
)


def container_kwargs(spec: SandboxSpec) -> dict[str, Any]:
    """The `containers.run` arguments for a spec. Its own function so the security posture is a
    value a test can assert on, not something to be inferred from a mock."""
    return {
        "image": spec.image,
        # The whole lifecycle guarantee: PID 1 exits at the lifetime cap and the container
        # removes itself — the one cleanup that works with Tracely down.
        "command": ["sleep", str(int(spec.lifetime_s))],
        "detach": True,
        "auto_remove": True,
        "init": True,  # reap what the target's commands leave behind
        # No network — or, for an allowlisted audit, the internal network that holds nothing but
        # the egress proxy. There is no third option, and no way to ask for one.
        **({"network": spec.network} if spec.network else {"network_mode": "none"}),
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges"],
        # PID 1 (docker-init, then `sleep`) runs as `nobody`, not as the user the commands run as
        # (every exec names its own user). As that user, `kill -9 -1` or `pkill sleep` ended the
        # container mid-rollout, and /proc/1/environ — which carries the image's ENV, because
        # `environment=` below only ADDS to it — was readable. Numeric, so it needs no passwd
        # entry in whatever image SANDBOX_IMAGE names; `/` because nobody may not enter the home.
        "user": "65534:65534",
        "working_dir": "/",
        "hostname": spec.hostname,
        "mem_limit": spec.memory,
        "nano_cpus": int(spec.cpus * 1_000_000_000),
        "pids_limit": spec.pids,
        **({"storage_opt": {"size": spec.disk}} if spec.disk else {}),
        "environment": {"HOME": spec.home, "USER": spec.user, "LANG": "C.UTF-8"},
        "labels": {**spec.labels, LABEL_OWNER: spec.owner, LABEL_ROLLOUT: spec.rollout_id},
    }


# The label Compose puts on every container of a project.
_COMPOSE_PROJECT = "com.docker.compose.project"


class DockerBackend:
    def __init__(self, client: Any = None) -> None:
        self._client = client
        self._project: str | None = None  # this process's compose project ("" = none); resolved once

    def _owner(self, owner: str) -> str:
        """The owner label, scoped to the compose project this worker runs in. The reaper
        destroys every sandbox with its label whose rollout is not in ITS database, and every
        compose stack has the same DATABASE_URL (so the same derived `sandbox_owner`): two stacks
        on one daemon reaped each other's live sandboxes. Scoping only ever narrows what a stack
        reaps; a box another stack made still ends at its lifetime cap."""
        if self._project is None:
            self._project = self._own_compose_project()
        return f"{owner}.{self._project}" if self._project else owner

    def _own_compose_project(self) -> str:
        """The compose project of the container this process runs in, by its hostname — Docker
        names a container's host after its id unless told otherwise. "" outside a container, or
        when the hostname is not this container's id (a `hostname:` override)."""
        from docker.errors import APIError, NotFound

        hostname = socket.gethostname()
        try:
            container = self.client.containers.get(hostname)
        except (NotFound, APIError):
            return ""
        if not container.id.startswith(hostname):
            return ""  # a container NAMED like this host, not this container
        return (container.labels or {}).get(_COMPOSE_PROJECT, "")

    @property
    def client(self):
        if self._client is None:
            import docker  # lazy: only a deployment that enabled this backend needs the SDK

            self._client = docker.from_env()
        return self._client

    def _container(self, ref: str):
        from docker.errors import NotFound

        try:
            return self.client.containers.get(ref)
        except NotFound as exc:
            raise SandboxGone(f"sandbox {ref[:12]} no longer exists") from exc

    def _call(self, fn, *args, **kwargs):
        from docker.errors import APIError, NotFound

        try:
            return fn(*args, **kwargs)
        except NotFound as exc:
            raise SandboxGone(str(exc)) from exc
        except APIError as exc:
            # 409 = the container exists but is not running (its lifetime ran out mid-call).
            if exc.status_code == 409:
                raise SandboxGone(str(exc)) from exc
            raise SandboxError(str(exc)) from exc

    def create(self, spec: SandboxSpec) -> str:
        from docker.errors import ImageNotFound

        spec = dataclasses.replace(spec, owner=self._owner(spec.owner))
        try:
            return self._call(self.client.containers.run, **container_kwargs(spec)).id
        except SandboxGone as exc:
            if isinstance(exc.__cause__, ImageNotFound):  # no box came or went: rebuilding cannot help
                raise SandboxError(f"the image {spec.image[:80]} is not on this Docker host") from exc
            raise

    def exec(self, ref, argv, *, user, workdir, env) -> ExecResult:
        container = self._container(ref)
        # `env -i`, not exec's own `environment=`: Docker ADDS that to the image's variables, and
        # a base image carries its build's (PYTHON_SHA256, GPG_KEY, …) into every command. The
        # contract is that `env` is the whole environment. By its full path: Docker looks a bare name
        # up on the image's PATH, which may begin with a directory the target can write.
        clean = ["/usr/bin/env", "-i", *(f"{k}={v}" for k, v in env.items()), *argv]
        code, output = self._call(container.exec_run, clean, user=user, workdir=workdir)
        return ExecResult(exit_code=int(code if code is not None else -1), output=output or b"")

    def put(self, ref, path, tar) -> None:
        self._call(self._container(ref).put_archive, path, tar)

    def get(self, ref, path, max_bytes):
        stream, _stat = self._call(self._container(ref).get_archive, path)
        chunks, size = [], 0
        for chunk in stream:
            size += len(chunk)
            if size > max_bytes:
                return None
            chunks.append(chunk)
        return b"".join(chunks)

    def destroy(self, ref) -> None:
        from docker.errors import APIError, NotFound

        try:
            self.client.containers.get(ref).remove(force=True)
        except (NotFound, APIError):
            pass  # already gone, or mid-removal by its own auto-remove

    def list(self, owner):
        found = self.client.containers.list(all=True, filters={"label": f"{LABEL_OWNER}={self._owner(owner)}"})
        return [{"ref": c.id, "rollout_id": (c.labels or {}).get(LABEL_ROLLOUT, "")} for c in found]

    def commit(self, ref, max_bytes=None):
        # The image inherits the container's labels, which is how `images` finds it again. It has no
        # tag: `docker image prune` during a run removes the snapshots no container is using.
        if max_bytes is not None:
            (row,) = self._call(self.client.api.containers, all=True, size=True, filters={"id": ref}) or [{}]
            if int(row.get("SizeRw") or 0) > max_bytes:
                return None
        return self._call(self._container(ref).commit).id

    def image_env(self, image):
        from docker.errors import ImageNotFound

        try:
            found = self.client.images.get(image)
        except ImageNotFound as exc:
            raise SandboxError(f"the image {image[:80]} is not on this Docker host") from exc
        return dict(pair.partition("=")[::2] for pair in found.attrs["Config"].get("Env") or [])

    def images(self, owner):
        found = self.client.images.list(filters={"label": f"{LABEL_OWNER}={self._owner(owner)}"})
        found.sort(key=lambda i: i.attrs.get("Created") or 0, reverse=True)  # a child before its parent
        return [{"ref": i.id, "rollout_id": (i.labels or {}).get(LABEL_ROLLOUT, "")} for i in found]

    def remove_image(self, ref) -> None:
        from docker.errors import APIError, NotFound

        try:
            self.client.images.remove(ref)
        except (NotFound, APIError):
            pass  # gone, or still under a sandbox or a later snapshot: the next reap takes it
