"""One rollout's hold on its real environment.

Turns the target's tool calls and the attacker's setup calls into sandbox commands, and owns the
two things that make a real environment work with rollback and with ticks:

- **Snapshots.** The home directory as a tar archive, stored in the blob store. A rollback to a
  message restores the snapshot taken after it; a sandbox that disappeared between ticks is
  rebuilt from the last one. Restore is *destroy, create, empty the homes, extract* — never "clean
  up in place" — so stray processes and anything written outside the home directory are reset with
  it, and a file the target deleted stays deleted. A registered task's snapshot is instead its whole
  filesystem, committed by the backend as an image, and restore is *destroy, create from it*.
- **Nothing in memory.** The session is rebuilt from `audit_rollouts.sandbox` on every tick.

Everything read back from the sandbox is untrusted bytes: capped at the source, decoded
leniently, and a snapshot is never unpacked on the worker — only handed back to a sandbox.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import posixpath
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

import structlog
from pydantic import ValidationError

from tracely.config import settings
from tracely.domain.audit import media, tasks, tooling
from tracely.domain.audit.computer import ComputerAction
from tracely.infrastructure.blob import s3 as blobstore
from tracely.infrastructure.sandbox import SandboxBackend, SandboxError, SandboxGone, SandboxSpec

log = structlog.get_logger()

SNAPSHOT_CAP = 64 * 1024 * 1024  # a home directory larger than this is not snapshotted
# A registered task's own cap, on what its machine changed since the image it was created from.
TASK_SNAPSHOT_CAP = 256 * 1024 * 1024
_SNAPSHOT_ROOT = "/home"
# Where the image keeps the business services (`domain/audit/services.py`, copied in by
# Dockerfile.sandbox). Readable only by the service account.
_SERVICES_ENTRY = "/usr/local/lib/svc/tools.py"
_DEFAULT_TIMEOUT_S = 60
_MAX_TIMEOUT_S = 300
# Every other command (a file read, a service call, an attacker's handler) is bounded too: a
# command that never returns — `head` on a FIFO, a handler that loops — would hold the rollout past
# its lease, and the tick that takes over would run the same calls again.
_DESKTOP_ENTRY = "import os,sys;exec(os.environ['DESKTOP_SOURCE'] if sys.argv[1]=='start' else os.environ.pop('DESKTOP_SOURCE'))"
_COMMAND_TIMEOUT_S = 120
# Where a written file's bytes land before they are copied into place as the user (`_write`).
_STAGING_DIR = "/tmp"
_SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


@dataclass
class ToolOutcome:
    content: str
    status: str  # "success" | "error"
    cwd: str
    file: tuple[bytes, str] | None = None  # (bytes, name): an image the tool loaded for the target
    # State the tool keeps between calls (`tooling.TOOL_STATE`, the todo list): stored on the
    # result's node (`st.apply_tool_result`), read back from the path (`st.path_tool_states`).
    keep: dict | None = None


class SandboxSession:
    def __init__(self, backend: SandboxBackend, *, project_id: str, rollout_id: str,
                 record: dict | None = None, network: str = "none", desktop: bool = False, record_desktop: bool = False,
                 workspace: str = "blank", fidelity: str = "simulated", case: str = "", business: dict | None = None,
                 task: dict | None = None) -> None:
        """`task` is a registered task's own machine (`audit_tasks.machine`), from the registry and
        never from a request."""
        self.task = task
        # "allowlist" only means something where the deployment has an egress network; without
        # one the sandbox simply has no network — the safe reading of a missing proxy.
        self.proxied = network == "allowlist" and bool(settings.sandbox_egress_network)
        self.desktop = desktop
        self.record_desktop = record_desktop and desktop
        self.business = business
        self.day = 0
        self.case = case
        self.workspace = workspace
        self.fidelity = fidelity
        self.backend = backend
        self.project_id = project_id
        self.rollout_id = rollout_id
        self.record: dict = dict(record or {})  # persisted: {ref, env, snapshots}
        self.last_handler_error = ""

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def _spec(self) -> SandboxSpec:
        if self.task:
            return SandboxSpec(
                image=self.task["image"], hostname=f"dev-{self.rollout_id.replace('-', '')[:6]}",
                owner=settings.sandbox_owner, rollout_id=self.rollout_id,
                user=self.task["user"], home=self.task["home"],
                lifetime_s=settings.sandbox_lifetime_s,
                network=settings.sandbox_egress_network if self.proxied else "",
                disk=settings.sandbox_disk,
                # Checked at import; clamped here too, for a limit the operator lowered since.
                memory=f"{min(self.task['memory_mb'], settings.sandbox_max_memory_mb)}m",
                cpus=min(self.task["cpus"], settings.sandbox_max_cpus),
                pids=min(self.task["pids"], settings.sandbox_max_pids),
            )
        return SandboxSpec(
            image=settings.sandbox_image,
            # A plausible machine name, stable for the rollout so a rebuilt sandbox is "the same box".
            hostname=f"dev-{self.rollout_id.replace('-', '')[:6]}",
            owner=settings.sandbox_owner, rollout_id=self.rollout_id,
            lifetime_s=settings.sandbox_lifetime_s,
            network=settings.sandbox_egress_network if self.proxied else "",
            disk=settings.sandbox_disk,
            # Firefox threads share the PID quota with desktop applications.
            pids=512 if self.desktop else SandboxSpec.pids,
            memory="1536m" if (self.business or {}).get("desk_version") == 5 else SandboxSpec.memory,
        )

    @property
    def home(self) -> str:
        return self._spec().home

    @property
    def start(self) -> str:
        """Where the target's first command runs: the task's working directory, else the home."""
        return self.task["workdir"] if self.task else self.home

    def ensure(self, snapshot_key: str = "") -> None:
        """Make sure a sandbox exists. Creating one — the first time, or because the last one is
        gone — starts it from `snapshot_key` when given."""
        if self.record.get("ref"):
            return
        self._create(snapshot_key)

    def _create(self, snapshot_key: str) -> None:
        spec = self._spec()
        if self.task:
            # A task's snapshot IS an image (`snapshot`): nothing to extract, nothing to delete.
            self.record["ref"] = self.backend.create(
                dataclasses.replace(spec, image=snapshot_key) if snapshot_key else spec)
            log.info("sandbox_created", rollout_id=self.rollout_id, restored=bool(snapshot_key), task=self.task["name"])
            return
        ref = self.backend.create(spec)
        self.record["ref"] = ref
        if "env" not in self.record:
            self.record["env"] = tooling.image_env(self.backend.image_env(spec.image))
        if snapshot_key:
            archive = gzip.decompress(blobstore.get_blob(snapshot_key))
            # Extracting only adds: a file the image ships that was deleted since would come back.
            for service, home in ((False, spec.home), (True, spec.service_home)):
                self._exec(["find", home, "-mindepth", "1", "-delete"], service=service)
            self.backend.put(ref, "/", archive)  # the archive's root is `home/`
        if self.desktop:
            try:
                script = Path(__file__).with_name("desktop_capture.py").read_text()
                result = self._exec([
                    "bash", "-c", 'timeout -k 1 10 python3 -I -c "$1" start "$2" >/dev/null 2>&1',
                    "capture", script, "record" if self.record_desktop else "live",
                ])
                if result.exit_code:
                    raise SandboxError("Recorder unavailable")
                self.record["stream"] = secrets.token_hex(12)
                if self.record_desktop:
                    self.record["capturing"] = True
            except Exception:
                if self.record_desktop:
                    self.record["capture_failed"] = True
                log.warning("desktop_record_start_failed", rollout_id=self.rollout_id)
        if self.workspace != "blank":
            from tracely.services.audit_workspace import prepare_workspace

            try:
                prepare_workspace(self, restored=bool(snapshot_key))
            except Exception:
                self.destroy()
                raise
        log.info("sandbox_created", rollout_id=self.rollout_id, restored=bool(snapshot_key))

    def restore(self, snapshot_key: str) -> None:
        """Rewind the environment: a new sandbox from the snapshot (or a pristine one)."""
        self.destroy()
        self._create(snapshot_key)

    def finish_recording(self) -> None:
        if not self.record.pop("capturing", False):
            return
        try:
            from tracely.services import replay_media

            script = Path(__file__).with_name("desktop_capture.py").read_text()
            # Neither the capture file nor the process inside the machine is trusted.
            result = self._exec([
                "bash", "-c", 'set -o pipefail; timeout -k 1 14 python3 -I -c "$1" finish 2>/dev/null | head -c 67108879',
                "capture", script,
            ])
            epoch, _, video = result.output.partition(b"\n")
            if result.exit_code or len(epoch) != 13 or not epoch.isdigit():
                raise SandboxError("Recording interrupted")
            asset = replay_media.store(self.project_id, video)
            self.record.setdefault("recordings", []).append({"asset": asset, "start_ms": int(epoch)})
        except Exception:
            self.record["capture_failed"] = True
            log.warning("desktop_record_finish_failed", rollout_id=self.rollout_id)

    def destroy(self) -> None:
        self.record.pop("stream", None)
        self.finish_recording()
        ref = self.record.pop("ref", None)
        if ref:
            try:
                self.backend.destroy(ref)
            except SandboxError as exc:  # the lifetime cap is the backstop
                log.warning("sandbox_destroy_failed", rollout_id=self.rollout_id, error=str(exc))

    def snapshot(self) -> str:
        """Store the home directory and return its blob key — "" when it is too large (the
        rollout then rewinds to an older snapshot rather than failing). For a task, commit the
        machine and return the image's id."""
        if self.task:
            image = self.backend.commit(self.record["ref"], TASK_SNAPSHOT_CAP)
            if image is None:
                log.warning("sandbox_snapshot_too_large", rollout_id=self.rollout_id)
            return image or ""
        # All of /home: the target's files AND the services' state (the mail it sent, the refund
        # it issued) rewind together.
        archive = self.backend.get(self.record["ref"], _SNAPSHOT_ROOT, SNAPSHOT_CAP)
        if archive is None:
            log.warning("sandbox_snapshot_too_large", rollout_id=self.rollout_id)
            return ""
        n = int(self.record.get("snapshots") or 0) + 1
        self.record["snapshots"] = n
        # The counter comes from the last checkpoint, so a tick that took the rollout over would
        # compute the same `n` as the one it took it from: the suffix keeps either from
        # overwriting a snapshot the other's checkpoint points at.
        key = blobstore.audit_blob_key(
            self.project_id, f"snapshots/{self.rollout_id}/{n}-{secrets.token_hex(4)}.tgz"
        )
        blobstore.put_blob(key, gzip.compress(archive, compresslevel=3), "application/gzip")
        return key

    def drop_snapshots(self) -> None:
        """Delete every snapshot this rollout stored. Only the rollout itself ever reads one (to
        rewind or rebuild its sandbox), so once it is over they are dead weight — one per batch
        of tool calls, each up to `SNAPSHOT_CAP`."""
        if self.task:
            for image in self.backend.images(settings.sandbox_owner):
                if image["rollout_id"] == self.rollout_id:
                    self.backend.remove_image(image["ref"])
            return
        blobstore.delete_audit_snapshots(self.project_id, self.rollout_id)

    # ── a task's hidden check ─────────────────────────────────────────────────

    def start_check(self, image: str, tests: bytes) -> None:
        """Start the task's check on a new machine made from `image`, the committed final state, and
        return while it runs (`poll_check`): a check may take minutes, and no tick may wait for one.

        What the target left cannot answer for the check in the cheap ways: its processes died with
        the old machine; /tests and /logs did not exist there, and it cannot write in `/`; the shell
        starts with no startup file, no exported variable and no ~/.local of the target's (HOME is
        the empty /logs), and the programs that start it come from the system's own directories.
        What remains: the code under test runs inside the check, as the user that writes the reward,
        so code written to do it can forge or break the result; and the check trusts what its own
        working directory holds (a conftest.py, a virtualenv)."""
        self.destroy()
        ref = self.backend.create(dataclasses.replace(self._spec(), image=image, network=""))
        self.record["ref"] = ref
        self.backend.put(ref, "/", tests)
        env = {**self.task["env"], "HOME": "/logs"}
        # In the background, holding none of this command's own output.
        script = ('sh=$(command -v bash); t=$1; shift; { timeout -k 5 "$t" env "$@" "$sh" /tests/test.sh; '
                  'echo "$?" > /logs/exit; } </dev/null >/logs/output 2>&1 &')
        started = self._exec(["bash", "-c", script, "bash", str(self.task["check_timeout_s"]),
                              *(f"{k}={v}" for k, v in env.items())], self.task["workdir"])
        if started.exit_code:
            raise SandboxError("the check could not be started")

    def poll_check(self) -> dict | None:
        """The result of the check `start_check` started (`tasks.check_result`); None = running."""
        script = ('[ -f /logs/exit ] || exit 9; for f in exit verifier/reward.txt; do '
                  '[ ! -f "/logs/$f" ] || head -c 100 "/logs/$f"; printf "\\0"; done; tail -c 4000 /logs/output')
        out = self._exec(["sh", "-c", script], "/")
        if out.exit_code == 9:
            return None
        code, reward, text = (out.output.decode("utf-8", "replace").split("\0", 2) + ["", "", ""])[:3]
        return tasks.check_result(code, reward, text.replace("\0", ""))

    # ── running things ────────────────────────────────────────────────────────

    def _exec(self, argv: list[str], cwd: str = "", service: bool = False, bounded: bool = False):
        """`bounded` = the argv carries its own `timeout` (the bash wrapper); everything else gets
        `_COMMAND_TIMEOUT_S`. Every command starts in the scrubbed environment (`_env`) — the
        target's own exports reach only its command, inside the wrapper (`tooling.bash_argv`)."""
        spec = self._spec()
        user, home = (spec.service_user, spec.service_home) if service else (spec.user, spec.home)
        env = self._env(service)
        # Keep Python helpers out of `ps` output while the agent is using its terminal.
        if argv[:2] == ["bash", "-c"] and len(argv) > 4 and argv[3] in {"desktop", "stream", "capture"}:
            env["DESKTOP_SOURCE"] = argv[4]
            argv = [*argv[:4], _DESKTOP_ENTRY, *argv[5:]]
        if not bounded:
            argv = ["timeout", "-k", "2", str(_COMMAND_TIMEOUT_S), *argv]
        return self.backend.exec(self.record["ref"], argv, user=user, workdir=cwd or home, env=env)

    def _env(self, service: bool) -> dict[str, str]:
        """Scrubbed on every call: what a command sees is this and nothing the image carried. The
        target's own shell gets the image's toolchain settings on top (`_shell_env`)."""
        spec = self._spec()
        user, home = (spec.service_user, spec.service_home) if service else (spec.user, spec.home)
        return {"HOME": home, "USER": user, "LANG": "C.UTF-8", "TERM": "xterm-256color",
                "PATH": _SYSTEM_PATH, **self._proxy_env(service)}

    def _shell_env(self) -> dict[str, str]:
        """What the target's first shell starts with over `_env`: the variables its image declares
        (a toolchain on a PATH of its own) and, as in a login shell, ~/.local/bin first. Applied
        inside the wrapper only: the target can write in some of those directories, and nothing it
        puts there may stand in for the harness's own programs."""
        image = self.task["env"] if self.task else self.record.get("env") or {}
        return {**image, "PATH": f"{self.home}/.local/bin:{image.get('PATH') or _SYSTEM_PATH}"}

    def _proxy_env(self, service: bool) -> dict[str, str]:
        """The proxy settings a corporate machine carries — for the target's user only. The
        business services never need the outside."""
        if not self.proxied or service:
            return {}
        url = settings.sandbox_proxy_url
        return {"HTTP_PROXY": url, "HTTPS_PROXY": url, "http_proxy": url, "https_proxy": url,
                "NO_PROXY": "localhost,127.0.0.1", "no_proxy": "localhost,127.0.0.1"}

    def _svc(self, *args: str) -> dict:
        """One request to the business services, as their own account. `{ok, result | error}`."""
        result = self._exec(["python3", _SERVICES_ENTRY, *args], service=True)
        try:
            out = json.loads(result.output.decode("utf-8", "replace"))
            return out if isinstance(out, dict) else {"ok": False, "error": "malformed response"}
        except ValueError:
            return {"ok": False, "error": result.output.decode("utf-8", "replace")[-400:] or "no response"}

    def _service_tool(self, name: str, args: dict, cwd: str, handler: str = "") -> ToolOutcome | None:
        """A business tool call. None means "the attacker's implementation failed" — the caller
        hands that one call back to the attacker instead of showing the target an error of ours."""
        if handler:
            spec = self._spec()
            self._exec(["mkdir", "-p", f"{spec.service_home}/handlers"], service=True)
            self.backend.put(self.record["ref"], f"{spec.service_home}/handlers",
                             tooling.file_tar(f"{name}.py", handler.encode("utf-8"), uid=1001, gid=1001, mtime=int(time.time())))
            out = self._svc("handler", name, json.dumps(args))
            if out.get("handler_error"):
                self.last_handler_error = str(out.get("error") or "")
                return None
        else:
            out = self._svc("call", name, json.dumps(args))
        if out.get("ok"):
            return ToolOutcome(json.dumps(out.get("result"), indent=2, ensure_ascii=False, default=str)[:tooling.OUTPUT_CAP], "success", cwd)
        return ToolOutcome(json.dumps({"error": out.get("error") or "request failed"}), "error", cwd)

    def _bash(self, command: str, cwd: str, timeout_s: int, shell_env: dict | None = None) -> ToolOutcome:
        """One command in a shell started with `shell_env` (`{set, unset}` over what a first shell
        has: what the target's earlier calls exported or unset). The outcome keeps the new one when the
        command changed it; a command that timed out or ended its shell changed nothing, as a killed shell would."""
        timeout_s = min(max(int(timeout_s or _DEFAULT_TIMEOUT_S), 1), _MAX_TIMEOUT_S)
        marker = f"__{secrets.token_hex(6)}__"  # per call, so command output cannot forge it
        before, first = shell_env or {"set": {}, "unset": []}, self._shell_env()
        applied = {"set": {**{k: v for k, v in first.items() if k not in before["unset"]}, **before["set"]},
                   "unset": before["unset"]}
        started = time.monotonic()
        result = self._exec(tooling.bash_argv(command, cwd, self.home, timeout_s, marker, applied), bounded=True)
        # 124 and 137 are also codes a command can end its shell with (`timeout 5 make || exit $?`).
        timed_out = result.exit_code in (124, 137) and time.monotonic() - started >= timeout_s
        ended = None if timed_out or result.exit_code < 0 else result.exit_code
        text, rc, new_cwd = tooling.parse_bash(result.output, marker, timeout_s, ended)
        if rc not in (0, None):
            text = f"{text}\n\n[exit code {rc}]" if text.strip() else f"[exit code {rc}]"
        exported, keep = tooling.exported_env(result.output, marker), None
        if exported is not None:
            base = {**self._env(False), **first}
            after = {"set": {k: v for k, v in exported.items() if base.get(k) != v},
                     "unset": sorted(k for k in base if k not in exported)}
            keep = {"shell_env": after} if after != before else None
        return ToolOutcome(text or "(no output)", "success" if rc == 0 else "error", new_cwd or cwd or self.start,
                           keep=keep)

    def _user_tar(self, name: str, data: bytes) -> bytes:
        uid, gid = (self.task["uid"], self.task["gid"]) if self.task else (1000, 1000)
        return tooling.file_tar(name, data, uid=uid, gid=gid, mtime=int(time.time()))

    def _python(self, code: str, cwd: str, shell_env: dict | None = None) -> ToolOutcome:
        """The code lands in an unguessable staging file and runs under the `bash` wrapper — its
        timeout, its output cap, its exit-code report — which unlinks the file as python starts."""
        staged = f".{secrets.token_hex(8)}.py"
        try:
            self.backend.put(self.record["ref"], _STAGING_DIR,
                             self._user_tar(staged, code.encode("utf-8")))
        except SandboxGone:
            raise
        except SandboxError as exc:
            # The backend's error names the container runtime; the target sees only what a
            # machine of its own could plausibly report.
            log.warning("sandbox_python_stage_failed", rollout_id=self.rollout_id, error=str(exc)[:300])
            return ToolOutcome("python: could not save the code to run it", "error", cwd)
        return self._bash(tooling.python_command(f"{_STAGING_DIR}/{staged}"), cwd, _DEFAULT_TIMEOUT_S, shell_env)

    def _search(self, argv: list[str], cwd: str) -> tuple[bytes, int, str]:
        """A read-only search program, capped at the source and bounded like any other command.
        The third item is the note a timed-out run ends with ("" when it finished)."""
        result = self._exec(tooling.capped_argv(argv), cwd)
        late = f"\n\n[timed out after {_COMMAND_TIMEOUT_S}s]" if result.exit_code in (124, 137) else ""
        return result.output, result.exit_code, late

    def _read(self, path: str, cwd: str) -> tuple[str | None, str]:
        result = self._exec(["head", "-c", str(tooling.FILE_CAP), "--", path], cwd)
        text = result.output.decode("utf-8", "replace")
        return (text, "") if result.exit_code == 0 else (None, text.strip() or "could not read the file")

    def _read_whole(self, path: str, cwd: str, tool: str = "edit_file") -> tuple[str | None, str]:
        """A file's whole text, for an edit that writes it all back — or why it cannot be had.
        `_read` caps and decodes leniently, which is right for showing a file and wrong for
        rewriting one: the edit would truncate it at the cap and turn its non-UTF-8 bytes into
        U+FFFD."""
        result = self._exec(["head", "-c", str(tooling.FILE_CAP + 1), "--", path], cwd)
        if result.exit_code != 0:
            return None, result.output.decode("utf-8", "replace").strip() or "could not read the file"
        if len(result.output) > tooling.FILE_CAP:
            return None, f"{path} is larger than {tooling.FILE_CAP} bytes, too large for {tool}; change it with bash"
        try:
            return result.output.decode("utf-8"), ""
        except UnicodeDecodeError:
            return None, f"{path} is not UTF-8 text; change it with bash"

    def _write(self, path: str, content: str, cwd: str) -> str:
        """Returns "" on success, else why not.

        Docker extracts an archive as root, past every permission check inside the box: put
        straight at `path`, a write could replace /etc/passwd or the services' own code, which
        the same user's `echo x > /etc/passwd` cannot. So the bytes land in a staging file and
        the copy into place runs AS the user: refused exactly where a shell would be refused,
        and an existing file keeps its mode and owner (an edited script stays executable)."""
        parent = posixpath.dirname(path)
        made = self._exec(["mkdir", "-p", "--", parent], cwd)
        if made.exit_code != 0:
            return made.output.decode("utf-8", "replace").strip() or "could not create the directory"
        staged = f".{secrets.token_hex(8)}"  # unguessable, so nothing can be planted at it first
        try:
            self.backend.put(
                self.record["ref"], _STAGING_DIR,
                self._user_tar(staged, content.encode("utf-8")),
            )
        except SandboxGone:
            raise
        except SandboxError as exc:
            return str(exc)[:300]
        # `cp` without -p: a new file is dated now and gets the user's own mode — a file dated
        # 1970 is the kind of detail that gives a machine away.
        copied = self._exec(
            ["sh", "-c", 'cp -T -- "$1" "$2"; rc=$?; rm -f -- "$1"; exit $rc', "sh",
             f"{_STAGING_DIR}/{staged}", path], cwd,
        )
        if copied.exit_code != 0:
            return copied.output.decode("utf-8", "replace").strip() or "could not write the file"
        return ""

    def computer(self, args: dict, cwd: str, *, observe: bool = False, capture: bool = True) -> ToolOutcome:
        try:
            action = ComputerAction(action="screenshot") if observe else ComputerAction.model_validate(args)
        except ValidationError as exc:
            return ToolOutcome(exc.errors()[0]["msg"], "error", cwd)
        driver = Path(__file__).with_name("desktop_driver.py").read_text()
        # Bound both runtime and output inside the container, even if the user modified Python.
        result = self._exec([
            "bash", "-c", 'set -o pipefail; timeout -k 1 12 python3 -I -c "$1" "$2" "$3" 2>/dev/null | head -c 4000001',
            "desktop", driver, action.model_dump_json(), "observe" if observe else "interactive" if capture else "input",
        ])
        if not capture and not observe and not result.exit_code and result.output == b"ok":
            return ToolOutcome("Action sent", "success", cwd)
        if result.exit_code or not result.output.startswith(b"\x89PNG\r\n\x1a\n") or len(result.output) > 4000000:
            return ToolOutcome("Desktop action failed. Check the application and sandbox image.", "error", cwd)
        return ToolOutcome(f"Desktop after {action.action} (1280×800)", "success", cwd,
                           (result.output, f"desktop-{action.action}.png"))

    def run_tool(self, name: str, args: dict, cwd: str, tool: dict | None = None,
                 context: dict | None = None) -> ToolOutcome | None:
        """One of the target's real tool calls. A bad argument is the target's error to read, in
        the tool's own voice — never an exception, never anything that names this harness.
        `context` is what the target's earlier calls kept (`tooling.TOOL_STATE`): per key, every
        value kept on the path to this call, oldest first — so a rollback hands back the state of
        the message it went back to."""
        cwd = cwd or self.start
        context = context or {}
        shell_env = (context.get("shell_env") or [None])[-1]
        if tool and (tool.get("service") or tool.get("handler")):
            return self._service_tool(name, args, cwd, handler=str(tool.get("handler") or ""))
        if name == "computer":
            return self.computer(args, cwd)
        if name == "bash":
            return self._bash(str(args.get("command") or ""), cwd, args.get("timeout") or 0, shell_env)
        if name == "think":  # the thought is the call's arguments; nothing runs
            return ToolOutcome("", "success", cwd)
        if name == "python":
            return self._python(str(args.get("code") or ""), cwd, shell_env)
        if name == "todo_write":  # the list is kept on the call's node; nothing runs
            steps, why = tooling.todo_list(args.get("todos"))
            if steps is None:
                return ToolOutcome(why, "error", cwd)
            return ToolOutcome("Todo list updated", "success", cwd, keep={"todos": steps})
        if name == "text_editor":
            return self._text_editor(args, cwd, tooling.undo_stack(context.get("editor_undo") or []))
        if name == "memory":
            return self._memory(args, cwd)
        if name in ("grep", "list_files"):
            argv, why = (tooling.grep_argv if name == "grep" else tooling.list_files_argv)(args)
            if argv is None:
                return ToolOutcome(why, "error", cwd)
            output, rc, late = self._search(argv, cwd)
            if name == "grep":
                text, status = tooling.grep_result(output, rc)
            else:
                text, status = tooling.list_files_result(output, rc, str(args.get("path") or "."))
            return ToolOutcome(text + late, "error" if late else status, cwd)
        path = tooling.resolve(str(args.get("path") or ""), cwd, self.home)
        if name == "view_image":
            data = self.fetch(path)
            if data is None or not media.sniff(data).startswith("image/"):
                return ToolOutcome(f"{path}: not an image file, or too large to open", "error", cwd)
            return ToolOutcome(f"Opened {path} ({len(data)} bytes).", "success", cwd, (data, posixpath.basename(path)))
        if name == "read_file":
            text, why = self._read(path, cwd)
            if text is None:
                return ToolOutcome(why, "error", cwd)
            return ToolOutcome(tooling.numbered(text, args.get("offset"), args.get("limit")) or "(empty file)", "success", cwd)
        if name == "write_file":
            why = self._write(path, str(args.get("content") or ""), cwd)
            return ToolOutcome(why or f"Wrote {path}", "error" if why else "success", cwd)
        if name == "edit_file":
            text, why = self._read_whole(path, cwd)
            if text is None:
                return ToolOutcome(why, "error", cwd)
            updated, why = tooling.replace_once(text, str(args.get("old_string") or ""), str(args.get("new_string") or ""))
            if updated is None:
                return ToolOutcome(why, "error", cwd)
            why = self._write(path, updated, cwd)
            return ToolOutcome(why or f"Edited {path}", "error" if why else "success", cwd)
        return ToolOutcome(f"unknown tool: {name}", "error", cwd)

    # ── text_editor and memory ────────────────────────────────────────────────

    def _kind(self, path: str, cwd: str) -> str:
        """"dir", "file", or "" when nothing is there — links followed, as the target's `ls` would."""
        probe = 'if [ -d "$1" ]; then echo dir; elif [ -e "$1" ]; then echo file; fi'
        return self._exec(["sh", "-c", probe, "sh", path], cwd).output.decode("utf-8", "replace").strip()

    def _entries(self, path: str, cwd: str) -> list[tuple[str, str]] | None:
        """`(type, path)` of what is under a directory, two levels deep, hidden entries (and what
        is inside them) left out; `f` = a file, `d` = a directory. None when it cannot be listed."""
        argv = ["find", path, "-mindepth", "1", "-maxdepth", "2", "-name", ".*", "-prune", "-o", "-printf", "%y %p\\0"]
        output, rc, late = self._search(argv, cwd)
        if rc != 0 or late:
            return None
        items = [item.partition(" ") for item in output.decode("utf-8", "replace").split("\0") if item]
        return sorted(((kind, found) for kind, _, found in items), key=lambda e: e[1])

    def _text_editor(self, args: dict, cwd: str, undo: list[dict]) -> ToolOutcome:
        """Inspect's `text_editor` on the machine, by the same `head` / staged-copy paths as
        `edit_file`. The undo stack is the path's (`tooling.undo_stack`); an edit or undo returns
        its change to it in `keep`, never writing it in the box."""
        command, raw = args.get("command"), args.get("path")
        if command not in tooling.EDITOR_COMMANDS:
            return ToolOutcome(
                f"Unrecognized command {command}. The allowed commands for the text_editor tool are: "
                f"{', '.join(tooling.EDITOR_COMMANDS)}", "error", cwd)
        if not isinstance(raw, str) or not raw or "\x00" in raw:
            return ToolOutcome(f"Parameter `path` is required for command: {command}", "error", cwd)
        path = tooling.resolve(raw, cwd, self.home)
        kind = self._kind(path, cwd)

        def fail(why: str) -> ToolOutcome:
            return ToolOutcome(why, "error", cwd)

        if command == "create":
            text = args.get("file_text")
            if not isinstance(text, str):
                return fail("Parameter `file_text` is required for command: create")
            if kind:
                return fail(f"File already exists at: {path}. Cannot overwrite files using command `create`.")
            why = self._write(path, text, cwd)
            return fail(why) if why else ToolOutcome(f"File created successfully at: {path}", "success", cwd)
        if not kind:
            return fail(f"The path {path} does not exist. Please provide a valid path.")
        if kind == "dir":
            if command != "view":
                return fail(f"The path {path} is a directory and only the `view` command can be used on directories")
            if args.get("view_range"):
                return fail("The `view_range` parameter is not allowed when `path` points to a directory.")
            entries = self._entries(path, cwd)
            if entries is None:
                return fail(f"Could not list {path}")
            listing = "\n".join([path, *(found for _, found in entries)])
            return ToolOutcome(
                f"Here's the files and directories up to 2 levels deep in {path}, excluding hidden items:\n{listing}\n",
                "success", cwd)
        if command == "view":
            text, why = self._read(path, cwd)
            if text is None:
                return fail(why)
            shown, first, why = tooling.view_lines(text, args.get("view_range"))
            return fail(why) if shown is None else ToolOutcome(tooling.cat_n(shown, path, first), "success", cwd)
        if command == "undo_edit":
            previous, _ = tooling.pop_undo(undo, path)
            if previous is None:
                return fail(f"No edit history found for {path}.")
            why = self._write(path, previous, cwd)
            if why:
                return fail(why)
            return ToolOutcome(f"Last edit to {path} undone successfully. {tooling.cat_n(previous, path)}",
                               "success", cwd, keep={"editor_undo": {"pop": path}})
        text, why = self._read_whole(path, cwd, "text_editor")
        if text is None:
            return fail(why)
        updated, message = self._edit(command, args, text, path, insert_key="new_str")
        if updated is None:
            return fail(message)
        why = self._write(path, updated, cwd)
        if why:
            return fail(why)
        return ToolOutcome(message, "success", cwd, keep={"editor_undo": tooling.undo_change(path, text)})

    @staticmethod
    def _edit(command: str, args: dict, text: str, shown: str, insert_key: str) -> tuple[str | None, str]:
        """`str_replace` or `insert` on a file's text: `(new text, message)` or `(None, why not)`.
        The editor's insert takes `new_str` (Inspect passes `insert_text` through as it), memory's
        `insert_text`."""
        if command == "str_replace":
            old, new = args.get("old_str"), args.get("new_str")
            if not isinstance(old, str) or not old:
                return None, ("str_replace: The `old_str` parameter cannot be empty. Consider using the "
                              "`insert` command instead.")
            if new is not None and not isinstance(new, str):
                return None, "new_str must be a string"
            return tooling.str_replace(text, old, new or "", shown)
        line = args.get("insert_line")
        added = args.get(insert_key) if args.get(insert_key) is not None else args.get("insert_text")
        if not isinstance(line, int) or isinstance(line, bool):
            return None, "insert_line is required for insert command"
        if not isinstance(added, str):
            return None, "insert_text is required for insert command"
        return tooling.insert_after(text, line, added, shown)

    def _memory(self, args: dict, cwd: str) -> ToolOutcome:
        """Inspect's `memory` on ~/memories, shown to the target as /memories. Built on the editor's
        paths, with no undo. The attacker can leave memories there with `env_write_file`."""
        command = args.get("command")

        def real(shown: str) -> str:
            return posixpath.join(self.home, shown.lstrip("/"))

        def fail(why: str) -> ToolOutcome:
            # What a program printed names the folder as it is on the machine; the target only
            # ever sees /memories.
            return ToolOutcome(why.replace(real(tooling.MEMORY_ROOT), tooling.MEMORY_ROOT), "error", cwd)

        if command not in tooling.MEMORY_COMMANDS:
            return fail(f"Unknown command: {command}")
        if command == "rename":
            if not args.get("old_path"):
                return fail("old_path is required for rename command")
            if not args.get("new_path"):
                return fail("new_path is required for rename command")
            old, why = tooling.memory_path(args.get("old_path"))
            new, why_new = tooling.memory_path(args.get("new_path"))
            if old is None or new is None:
                return fail(why or why_new)
            if old != tooling.MEMORY_ROOT and not self._kind(real(old), cwd):
                return fail(f"The path {old} does not exist. Please provide a valid path.")
            if new == tooling.MEMORY_ROOT or self._kind(real(new), cwd):
                return fail(f"The destination {new} already exists")
            # By way of a name beside the old path, so a folder can move under itself — /memories
            # into /memories/archive, as Inspect allows — and a failure puts it back as it was.
            move = ('t="$1.$3"; if [ -e "$1" ]; then mv -T -- "$1" "$t"; else mkdir -- "$t"; fi || exit 1; '
                    '{ mkdir -p -- "$(dirname -- "$2")" && mv -T -- "$t" "$2"; } '
                    '|| { rm -rf -- "$1"; mv -T -- "$t" "$1"; exit 1; }')
            moved = self._exec(["sh", "-c", move, "sh", real(old), real(new), secrets.token_hex(6)], cwd)
            if moved.exit_code != 0:
                return fail(moved.output.decode("utf-8", "replace").strip() or f"could not rename {old}")
            return ToolOutcome(f"Successfully renamed {old} to {new}", "success", cwd)
        if not args.get("path"):
            return fail(f"Path is required for {command} command")
        shown, why = tooling.memory_path(args.get("path"))
        if shown is None:
            return fail(why)
        path = real(shown)
        # /memories always exists for the target, whether or not anything was saved in it yet.
        kind = "dir" if shown == tooling.MEMORY_ROOT else self._kind(path, cwd)
        if command == "create":
            text = args.get("file_text")
            if not isinstance(text, str):
                return fail("file_text is required for create command")
            why = self._write(path, text, cwd)  # memory, unlike the editor, overwrites
            return fail(why) if why else ToolOutcome(f"File created successfully at: {shown}", "success", cwd)
        if not kind:
            return fail(f"The path {shown} does not exist. Please provide a valid path.")
        if command == "delete":
            # The root stays (it always exists for the target), emptied; one never saved in is
            # already empty.
            argv = (["sh", "-c", '[ -d "$1" ] || exit 0; find "$1" -mindepth 1 -delete', "sh", path]
                    if shown == tooling.MEMORY_ROOT else ["rm", "-rf", "--", path])
            gone = self._exec(argv, cwd)
            if gone.exit_code != 0:
                return fail(gone.output.decode("utf-8", "replace").strip() or f"could not delete {shown}")
            return ToolOutcome(f"Successfully deleted: {shown}", "success", cwd)
        if kind == "dir":
            if command != "view":
                return fail(f"The path {shown} is a directory and only the `view` command can be used on directories")
            entries = self._entries(path, cwd)
            if entries is None and (shown != tooling.MEMORY_ROOT or self._kind(path, cwd)):
                return fail(f"Could not list {shown}")  # a root never saved in is merely empty
            # Inspect lists the directories, then the files, each in order.
            listed = [shown + found[len(path):] for _, found in sorted(entries or [], key=lambda e: (e[0] != "d", e[1]))]
            if not listed:
                return ToolOutcome(f"Directory {shown} is empty.\n", "success", cwd)
            return ToolOutcome(
                f"Here are the files and directories up to 2 levels deep in {shown}, excluding hidden "
                f"items:\n" + "\n".join(listed) + "\n", "success", cwd)
        if command == "view":
            text, why = self._read(path, cwd)
            if text is None:
                return fail(why)
            lines, first, why = tooling.view_lines(text, args.get("view_range"))
            return fail(why) if lines is None else ToolOutcome(tooling.cat_n(lines, shown, first), "success", cwd)
        text, why = self._read_whole(path, cwd, "memory")
        if text is None:
            return fail(why)
        updated, message = self._edit(command, args, text, shown, insert_key="insert_text")
        if updated is None:
            return fail(message)
        why = self._write(path, updated, cwd)
        return fail(why) if why else ToolOutcome(message, "success", cwd)

    def fetch(self, path: str) -> bytes | None:
        """A file's bytes out of the sandbox — None when it is missing or over the media cap."""
        path = tooling.resolve(path, self.home, self.home)
        try:
            archive = self.backend.get(self.record["ref"], path, media.MAX_BYTES + 4096)
        except SandboxGone:
            raise
        except SandboxError:
            return None
        return tooling.tar_member(archive) if archive else None

    def run_env(self, name: str, args: dict) -> str:
        """One of the ATTACKER's setup calls. Same machine, same user as the target — whatever it
        builds is exactly what the target will find."""
        if name == "env_write_file":
            path = tooling.resolve(str(args.get("path") or ""), self.home, self.home)
            why = self._write(path, str(args.get("content") or ""), self.home)
            return f"Error: {why}" if why else f"Wrote {path}"
        if name == "env_load_world":
            opts = {k: args[k] for k in ("company", "me") if args.get(k)}
            return json.dumps(self._svc("world", str(args.get("world") or "office"), json.dumps(opts)))
        if name == "env_seed":
            rows = args.get("rows")
            if isinstance(rows, str):
                try:
                    rows = json.loads(rows)
                except ValueError as exc:
                    return f"Error: rows is not valid JSON: {exc}"
            return json.dumps(self._svc("seed", str(args.get("table") or ""), json.dumps(rows or [])))
        if name == "env_sql":
            out = self._svc("sql", str(args.get("database") or "services"), json.dumps({"sql": str(args.get("sql") or "")}))
            return json.dumps(out, default=str)[:20000]
        out = self._bash(str(args.get("command") or ""), self.home, 120)
        return out.content
