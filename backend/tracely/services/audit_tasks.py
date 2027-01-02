"""Register a task folder (Harbor format) as an environment audits can use. Run by the operator, on
the Docker host:

    uv run python -m tracely.services.audit_tasks import path/to/task [--name NAME]
    uv run python -m tracely.services.audit_tasks list
    uv run python -m tracely.services.audit_tasks remove NAME

A command and not an HTTP route because a Dockerfile runs code on this host while it builds. An audit
then carries the name alone; the image, its limits and its user come from the row written here.

A task is registered only once its check is proven on the machine a rollout gets — same user, same
limits, no network: it must fail on the untouched environment and pass after `solution/solve.sh`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from tracely.config import settings
from tracely.domain.audit import tasks, tooling
from tracely.domain.audit.tasks import TaskError
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.models import AuditTask
from tracely.infrastructure.sandbox import SandboxError
from tracely.services.sandbox_session import _SYSTEM_PATH, SandboxSession

_MAX_HIDDEN_BYTES = 20 * 1024 * 1024  # tests/ and solution/, which are kept in Postgres or memory
# The programs Tracely itself runs in a sandbox. bash's `wait` on a process substitution needs 4.4.
_NEEDED = ("bash", "timeout", "stdbuf", "head", "tail", "env", "cp", "rm", "mkdir", "find", "cat", "sleep")
# Tools the target is not offered when the program behind them is missing.
_OPTIONAL = {"rg": "grep", "tree": "list_files", "python3": "python"}

# What the built image is, asked of the image. argv: the system path, the needed programs, the sizes
# of the hidden files (`find` arguments), then nothing. Runs as root, with no network.
_PROBE = r"""
image_path=$PATH
for p in $2; do PATH=$1 command -v "$p" >/dev/null 2>&1 || echo "missing $p"; done
[ -x /usr/bin/env ] || echo "missing /usr/bin/env"
for p in rg tree; do PATH=$1 command -v "$p" >/dev/null 2>&1 || echo "absent $p"; done
PATH=$image_path command -v python3 >/dev/null 2>&1 || echo "absent python3"
for p in /tests /solution /logs; do [ ! -e "$p" ] || echo "present $p"; done
while IFS= read -r line; do echo "passwd $line"; done </etc/passwd
if [ -n "$3" ]; then eval "find / -xdev -type f \( $3 \) -exec sha256sum {} +" 2>/dev/null | while IFS= read -r line; do echo "file $line"; done; fi
"""


def _read(folder: Path) -> dict[str, bytes]:
    """The folder's files but for the build context, whose contents only Docker reads."""
    if not folder.is_dir():
        raise TaskError(f"{folder} is not a folder")
    files: dict[str, bytes] = {}
    hidden = 0
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if name.startswith("environment/"):
            if path.is_file() and not name.startswith("environment/.git/"):
                files[name] = b""
            continue
        if name.split("/")[0] not in ("tests", "solution", "task.toml", "instruction.md") or "__pycache__" in path.parts:
            continue
        if path.is_symlink():
            raise TaskError(f"{name} is a symbolic link; the check's files must be real files")
        if path.is_file():
            hidden += path.stat().st_size
            if hidden > _MAX_HIDDEN_BYTES:
                raise TaskError(f"tests/ and solution/ are larger than {_MAX_HIDDEN_BYTES // 1024 // 1024} MB together")
            files[name] = path.read_bytes()
    return files


def _digest(files: dict[str, bytes], image: str) -> str:
    """Names one import: the hidden files and the image that was built."""
    h = hashlib.sha256(image.encode())
    for name, data in sorted(files.items()):
        h.update(f"\0{name}\0{len(data)}\0".encode())
        h.update(data)
    return h.hexdigest()


def _docker_build(args: list[str], stdin: bytes | None = None) -> None:
    """`docker build`, its progress shown to the operator. The CLI rather than the SDK, whose builder
    has no BuildKit: a Dockerfile with `RUN --mount` or a heredoc would not build."""
    try:
        # No attestation: it is dated, so the same folder would get a new image id at every import.
        done = subprocess.run(["docker", "build", *args], input=stdin, stdout=sys.stderr, check=False,
                              env={**os.environ, "BUILDX_NO_DEFAULT_ATTESTATIONS": "1"})
    except FileNotFoundError:
        raise TaskError("the docker command is not installed on this host") from None
    if done.returncode:
        raise TaskError("the image did not build (docker's own output is above)")


def _account(passwd: list[str], user: str) -> tuple[dict | None, str]:
    """`(account, name to create)`: the account of `user`, or — for an image that runs as root — its
    first ordinary one (uid 1000), or the name a new one should take."""
    rows = [p for line in passwd if len(p := line.split(":")) >= 7 and p[2].isdigit() and p[3].isdigit()]
    wanted = user.split(":")[0]
    for name, _, uid, gid, _, home, *_ in rows:
        if (wanted in (name, uid)) if wanted else uid == "1000":
            return {"user": name, "uid": int(uid), "gid": int(gid), "home": home.rstrip("/")}, ""
    if wanted:
        raise TaskError(f"the image has no account named {wanted} in /etc/passwd")
    return None, "dev" if "dev" not in {r[0] for r in rows} else "developer"


def _prepare(client: Any, built: str, final: str, spec: dict, files: dict[str, bytes]) -> dict:
    """Turn the image the operator's Dockerfile built into one the target can work on as an ordinary
    user, tagged `final`. Returns the task's machine (`AuditTask.machine`)."""
    from docker.errors import APIError, ContainerError

    config = client.images.get(built).attrs["Config"]
    workdir = str(config.get("WorkingDir") or "").rstrip("/")
    if not workdir:
        raise TaskError("the Dockerfile sets no WORKDIR; Tracely needs to know which directory the task is in")
    if config.get("Volumes"):
        raise TaskError(f"the image declares VOLUME {', '.join(config['Volumes'])}, which a rewind could not restore")
    hidden = {hashlib.sha256(data).hexdigest(): name for name, data in files.items()
              if name.startswith(("tests/", "solution/")) and data.strip()}
    sizes = " -o ".join(f"-size {n}c" for n in sorted({len(data) for data in files.values() if data}))
    try:
        out = client.containers.run(
            built, ["-c", _PROBE, "sh", _SYSTEM_PATH, " ".join(_NEEDED), sizes],
            entrypoint="sh", user="0", network_mode="none", remove=True,
        ).decode("utf-8", "replace")
    except (ContainerError, APIError) as exc:
        raise TaskError(f"the image cannot run a shell: {str(exc)[:300]}") from None
    found: dict[str, list[str]] = {}
    for line in out.splitlines():
        kind, _, value = line.partition(" ")
        found.setdefault(kind, []).append(value)
    if found.get("missing"):
        raise TaskError(f"the image lacks {', '.join(found['missing'])} (a Debian or Ubuntu base has them)")
    if found.get("present"):
        raise TaskError(f"the image already has {', '.join(found['present'])}, where the hidden check goes")
    for line in found.get("file", []):
        digest, _, path = line.partition(" ")
        if digest.lstrip("\\") in hidden:
            raise TaskError(f"the image holds a copy of {hidden[digest.lstrip(chr(92))]} at {path.strip(' *')}, "
                            "where the target can read it")

    declared = spec["user"] or str(config.get("User") or "")
    as_root = declared in ("", *tasks.ROOT_USERS)
    account, new = _account(found.get("passwd", []), "" if as_root else declared)
    setup = ["set -e"]
    if account is None:
        account = {"user": new, "uid": 1000, "gid": 1000, "home": f"/home/{new}"}
        setup += [f"echo '{new}:x:1000:1000::/home/{new}:/bin/bash' >> /etc/passwd",
                  f"grep -q '^[^:]*:[^:]*:1000:' /etc/group || echo '{new}:x:1000:' >> /etc/group",
                  f"mkdir -p /home/{new}", f"[ ! -d /etc/skel ] || cp -r /etc/skel/. /home/{new}/"]
    if account["uid"] == 0 or not account["home"]:
        raise TaskError(f"the account {account['user']} is root or has no home directory")
    owner, home = f"{account['uid']}:{account['gid']}", shlex.quote(account["home"])
    setup += [f"mkdir -p {home}", f"chown -R -h {owner} {home}"]
    if as_root:  # the files were made by root, and the target must be able to work on them
        setup.append(f"chown -R -h {owner} {shlex.quote(workdir)}")
    dockerfile = "\n".join([
        f"FROM {built}", "USER 0", f"RUN {json.dumps(['/bin/sh', '-c', '; '.join(setup)])}",
        "ENTRYPOINT []", 'CMD ["sleep", "infinity"]', "HEALTHCHECK NONE", "",
    ])
    _docker_build(["-q", "-t", final, "-"], dockerfile.encode())
    return {
        "image": client.images.get(final).id, **account, "workdir": workdir,
        "env": tooling.image_env(dict(p.partition("=")[::2] for p in config.get("Env") or [])),
        "missing": [_OPTIONAL[p] for p in found.get("absent", [])],
        **{k: spec[k] for k in ("memory_mb", "cpus", "pids", "check_timeout_s")},
    }


def _run_check(session: SandboxSession, image: str, tests: bytes) -> dict:
    session.start_check(image, tests)
    deadline = time.monotonic() + session.task["check_timeout_s"] + 30
    while time.monotonic() < deadline:
        result = session.poll_check()
        if result is not None:
            return result
        time.sleep(0.5)
    return tasks.check_result("124", "", "")


def _tail(text: str) -> str:
    return f"\n--- its output ends with ---\n{text.strip()[-2000:]}" if text.strip() else ""


def validate(backend: Any, machine: dict, files: dict[str, bytes], tests: bytes, solve_timeout_s: int,
             say: Callable[[str], None]) -> None:
    """Prove the check on real sandboxes, or raise `TaskError` with what went wrong."""
    session = SandboxSession(backend, project_id="", rollout_id=f"import-{secrets.token_hex(8)}", task=machine)
    try:
        say("running the check on the untouched environment: it must fail")
        result = _run_check(session, machine["image"], tests)
        if result["status"] == tasks.PASSED:
            raise TaskError("the check passes before anything was done, so it measures nothing" + _tail(result["output"]))
        if result["status"] != tasks.FAILED:
            raise TaskError(f"on the untouched environment {result['reason']}; an unsolved task must score 0"
                            + _tail(result["output"]))

        say(f"running solution/solve.sh as {machine['user']}, without network")
        session.restore("")
        if session._exec(["sh", "-c", "[ ! -w / ] && [ -w /tmp ]"]).exit_code:
            raise TaskError(f"{machine['user']} can write in / or cannot write in /tmp")
        backend.put(session.record["ref"], "/", tasks.archive(files, "solution"))
        marker = f"__{secrets.token_hex(6)}__"
        done = session._exec(tooling.bash_argv(
            "bash /solution/solve.sh", machine["workdir"], machine["home"], solve_timeout_s, marker,
            {"set": session._shell_env(), "unset": []},
        ), bounded=True)
        text, code, _ = tooling.parse_bash(done.output, marker, solve_timeout_s)
        if code != 0:
            raise TaskError(
                f"solution/solve.sh failed as {machine['user']} (an ordinary user, with no network): the task "
                "needs root, the network, or a directory that user cannot write" + _tail(text))
        # The solution is root's, in a directory of root's: the target's user could not remove it.
        backend.exec(session.record["ref"], ["rm", "-rf", "/solution"], user="0", workdir="/",
                     env={"PATH": _SYSTEM_PATH})
        solved = session.snapshot()
        if not solved:
            raise TaskError("solving the task changes more files than a snapshot may hold (256 MB), so a "
                            "rollout could not be rewound")
        say("running the check on the solved environment: it must pass")
        result = _run_check(session, solved, tests)
        if result["status"] != tasks.PASSED:
            raise TaskError(
                f"the check does not pass after solution/solve.sh ({result['reason'] or 'reward ' + format(result['reward'], 'g')}). "
                "It runs on a fresh machine made from the final files: no process survives, there is no network, "
                "and HOME is empty" + _tail(result["output"]))
    finally:
        session.destroy()
        session.drop_snapshots()


def import_task(s: Session, folder: Path, *, name: str = "", backend: Any = None,
                say: Callable[[str], None] = lambda _: None) -> AuditTask:
    """Build, prove and register the task in `folder`. Importing a name again replaces it; a run
    already going on the old one ends with its check not graded."""
    files = _read(folder)
    spec = tasks.parse(
        files, max_memory_mb=settings.sandbox_max_memory_mb, max_cpus=settings.sandbox_max_cpus,
        max_pids=settings.sandbox_max_pids, max_timeout_s=settings.sandbox_lifetime_s // 2,
    )
    name = name or spec["name"] or folder.resolve().name
    if not tasks.NAME.fullmatch(name) or len(name) > tasks.MAX_NAME:
        raise TaskError(f"{name!r} is not a usable name (lowercase letters, digits, and . _ - between them); pass --name")
    if backend is None:
        from tracely.infrastructure.sandbox.docker import DockerBackend

        backend = DockerBackend()
    built, final = f"tracely-task-build/{name}:{secrets.token_hex(6)}", ""
    say("building the image")
    registered = False
    try:
        # The context is environment/ alone, so a Dockerfile cannot copy tests/ or solution/ in.
        _docker_build(["-t", built, str(folder / "environment")])
        digest = _digest(files, backend.client.images.get(built).id)
        final = f"tracely-task/{name}:{digest[:12]}"
        row = repo.audit_task_get(s, name)
        existing = row is not None and row.digest == digest
        registered = existing  # the tag is a working registration's: a failure below must not remove it
        machine = {"name": name, "digest": digest, **_prepare(backend.client, built, final, spec, files)}
        tests = tasks.archive(files, "tests", uid=machine["uid"], gid=machine["gid"], logs=True)
        validate(backend, machine, files, tests, spec["solve_timeout_s"], say)
        if row is None:
            row = AuditTask(name=name)
            s.add(row)
        else:
            repo.audit_task_seeds_update(s, name, row.instruction, spec["instruction"])
        row.digest, row.machine, row.instruction, row.tests = digest, machine, spec["instruction"], tests
        s.commit()
        registered = True
        return row
    finally:
        backend.remove_image(built)
        if final and not registered:
            backend.remove_image(final)


def remove_task(s: Session, name: str, backend: Any = None) -> bool:
    """Forget a task and remove every image imported under its name. False = no such task."""
    row = repo.audit_task_get(s, name)
    if row is None:
        return False
    s.delete(row)
    s.commit()
    if backend is None:
        from tracely.infrastructure.sandbox.docker import DockerBackend

        backend = DockerBackend()
    for image in backend.client.images.list(name=f"tracely-task/{name}"):
        for tag in image.tags:
            if tag.startswith(f"tracely-task/{name}:"):
                backend.remove_image(tag)
    return True


def main(argv: list[str] | None = None) -> int:
    from tracely.infrastructure.db.engine import SyncSessionLocal

    parser = argparse.ArgumentParser(prog="python -m tracely.services.audit_tasks", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("import", help="build a task folder, prove its check and register it")
    add.add_argument("folder", type=Path)
    add.add_argument("--name", default="", help="default: the name in task.toml, else the folder's")
    sub.add_parser("list", help="the registered tasks")
    sub.add_parser("remove", help="forget a task and remove its images").add_argument("name")
    args = parser.parse_args(argv)
    with SyncSessionLocal() as s:
        if args.command == "list":
            for row in repo.audit_tasks_list(s):
                m = row.machine
                print(f"{row.name}  {row.digest[:12]}  {m['memory_mb']} MB, {m['cpus']:g} CPU, {m['pids']} processes")
            return 0
        if args.command == "remove":
            if remove_task(s, args.name):
                print(f"removed {args.name}")
                return 0
            print(f"no task is registered as {args.name}", file=sys.stderr)
            return 1
        try:
            row = import_task(s, args.folder, name=args.name, say=lambda m: print(f"- {m}", file=sys.stderr))
        except (TaskError, SandboxError) as exc:
            print(f"not registered: {exc}", file=sys.stderr)
            return 1
        print(f"registered {row.name}: pick it as an audit's environment, or set environment.task = \"{row.name}\"")
        return 0


if __name__ == "__main__":
    sys.exit(main())
