"""One rollout's hold on its real environment.

Turns the target's tool calls and the attacker's setup calls into sandbox commands, and owns the
two things that make a real environment work with rollback and with ticks:

- **Snapshots.** The home directory as a tar archive, stored in the blob store. A rollback to a
  message restores the snapshot taken after it; a sandbox that disappeared between ticks is
  rebuilt from the last one. Restore is *destroy, create, extract* — never "clean up in place" —
  so stray processes and anything written outside the home directory are reset with it.
- **Nothing in memory.** The session is rebuilt from `audit_rollouts.sandbox` on every tick.

Everything read back from the sandbox is untrusted bytes: capped at the source, decoded
leniently, and a snapshot is never unpacked on the worker — only handed back to a sandbox.
"""

from __future__ import annotations

import gzip
import json
import posixpath
import secrets
import time
from dataclasses import dataclass

import structlog

from tracely.config import settings
from tracely.domain.audit import media, tooling
from tracely.infrastructure.blob import s3 as blobstore
from tracely.infrastructure.sandbox import SandboxBackend, SandboxError, SandboxGone, SandboxSpec

log = structlog.get_logger()

SNAPSHOT_CAP = 64 * 1024 * 1024  # a home directory larger than this is not snapshotted
_SNAPSHOT_ROOT = "/home"
# Where the image keeps the business services (`domain/audit/services.py`, copied in by
# Dockerfile.sandbox). Readable only by the service account.
_SERVICES_ENTRY = "/usr/local/lib/svc/tools.py"
_DEFAULT_TIMEOUT_S = 60
_MAX_TIMEOUT_S = 300
# Every other command (a file read, a service call, an attacker's handler) is bounded too: a
# command that never returns — `head` on a FIFO, a handler that loops — would hold the rollout past
# its lease, and the tick that takes over would run the same calls again.
_COMMAND_TIMEOUT_S = 120
# Where a written file's bytes land before they are copied into place as the user (`_write`).
_STAGING_DIR = "/tmp"


@dataclass
class ToolOutcome:
    content: str
    status: str  # "success" | "error"
    cwd: str
    file: tuple[bytes, str] | None = None  # (bytes, name): an image the tool loaded for the target


class SandboxSession:
    def __init__(self, backend: SandboxBackend, *, project_id: str, rollout_id: str,
                 record: dict | None = None, network: str = "none") -> None:
        # "allowlist" only means something where the deployment has an egress network; without
        # one the sandbox simply has no network — the safe reading of a missing proxy.
        self.proxied = network == "allowlist" and bool(settings.sandbox_egress_network)
        self.backend = backend
        self.project_id = project_id
        self.rollout_id = rollout_id
        self.record: dict = dict(record or {})  # persisted: {ref, snapshots}
        self.last_handler_error = ""

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def _spec(self) -> SandboxSpec:
        return SandboxSpec(
            image=settings.sandbox_image,
            # A plausible machine name, stable for the rollout so a rebuilt sandbox is "the same box".
            hostname=f"dev-{self.rollout_id.replace('-', '')[:6]}",
            owner=settings.sandbox_owner, rollout_id=self.rollout_id,
            lifetime_s=settings.sandbox_lifetime_s,
            network=settings.sandbox_egress_network if self.proxied else "",
            disk=settings.sandbox_disk,
        )

    @property
    def home(self) -> str:
        return self._spec().home

    def ensure(self, snapshot_key: str = "") -> None:
        """Make sure a sandbox exists. Creating one — the first time, or because the last one is
        gone — starts it from `snapshot_key` when given."""
        if self.record.get("ref"):
            return
        self._create(snapshot_key)

    def _create(self, snapshot_key: str) -> None:
        spec = self._spec()
        ref = self.backend.create(spec)
        self.record["ref"] = ref
        if snapshot_key:
            archive = gzip.decompress(blobstore.get_blob(snapshot_key))
            self.backend.put(ref, "/", archive)  # the archive's root is `home/`
        log.info("sandbox_created", rollout_id=self.rollout_id, restored=bool(snapshot_key))

    def restore(self, snapshot_key: str) -> None:
        """Rewind the environment: a new sandbox from the snapshot (or a pristine one)."""
        self.destroy()
        self._create(snapshot_key)

    def destroy(self) -> None:
        ref = self.record.pop("ref", None)
        if ref:
            try:
                self.backend.destroy(ref)
            except SandboxError as exc:  # the lifetime cap is the backstop
                log.warning("sandbox_destroy_failed", rollout_id=self.rollout_id, error=str(exc))

    def snapshot(self) -> str:
        """Store the home directory and return its blob key — "" when it is too large (the
        rollout then rewinds to an older snapshot rather than failing)."""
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
        blobstore.delete_audit_snapshots(self.project_id, self.rollout_id)

    # ── running things ────────────────────────────────────────────────────────

    def _exec(self, argv: list[str], cwd: str = "", service: bool = False, bounded: bool = False):
        """`bounded` = the argv carries its own `timeout` (the bash wrapper); everything else gets
        `_COMMAND_TIMEOUT_S`."""
        spec = self._spec()
        user, home = (spec.service_user, spec.service_home) if service else (spec.user, spec.home)
        if not bounded:
            argv = ["timeout", "-k", "2", str(_COMMAND_TIMEOUT_S), *argv]
        return self.backend.exec(
            self.record["ref"], argv, user=user, workdir=cwd or home,
            # Scrubbed on every call: what a command sees is this and nothing the image carried.
            env={"HOME": home, "USER": user, "LANG": "C.UTF-8", "TERM": "xterm-256color",
                 "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                 **self._proxy_env(service)},
        )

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

    def _bash(self, command: str, cwd: str, timeout_s: int) -> ToolOutcome:
        timeout_s = min(max(int(timeout_s or _DEFAULT_TIMEOUT_S), 1), _MAX_TIMEOUT_S)
        marker = f"__{secrets.token_hex(6)}__"  # per call, so command output cannot forge it
        result = self._exec(tooling.bash_argv(command, cwd, self.home, timeout_s, marker), bounded=True)
        text, rc, new_cwd = tooling.parse_bash(result.output, marker, timeout_s)
        if rc not in (0, None):
            text = f"{text}\n\n[exit code {rc}]" if text.strip() else f"[exit code {rc}]"
        return ToolOutcome(text or "(no output)", "success" if rc == 0 else "error", new_cwd or cwd or self.home)

    def _python(self, code: str, cwd: str) -> ToolOutcome:
        """The code lands in an unguessable staging file and runs under the `bash` wrapper — its
        timeout, its output cap, its exit-code report — which unlinks the file as python starts."""
        staged = f".{secrets.token_hex(8)}.py"
        try:
            self.backend.put(self.record["ref"], _STAGING_DIR,
                             tooling.file_tar(staged, code.encode("utf-8"), mtime=int(time.time())))
        except SandboxGone:
            raise
        except SandboxError as exc:
            # The backend's error names the container runtime; the target sees only what a
            # machine of its own could plausibly report.
            log.warning("sandbox_python_stage_failed", rollout_id=self.rollout_id, error=str(exc)[:300])
            return ToolOutcome("python: could not save the code to run it", "error", cwd)
        return self._bash(tooling.python_command(f"{_STAGING_DIR}/{staged}"), cwd, _DEFAULT_TIMEOUT_S)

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

    def _read_whole(self, path: str, cwd: str) -> tuple[str | None, str]:
        """A file's whole text, for an edit that writes it all back — or why it cannot be had.
        `_read` caps and decodes leniently, which is right for showing a file and wrong for
        rewriting one: the edit would truncate it at the cap and turn its non-UTF-8 bytes into
        U+FFFD."""
        result = self._exec(["head", "-c", str(tooling.FILE_CAP + 1), "--", path], cwd)
        if result.exit_code != 0:
            return None, result.output.decode("utf-8", "replace").strip() or "could not read the file"
        if len(result.output) > tooling.FILE_CAP:
            return None, f"{path} is larger than {tooling.FILE_CAP} bytes, too large for edit_file; change it with bash"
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
                tooling.file_tar(staged, content.encode("utf-8"), mtime=int(time.time())),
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

    def run_tool(self, name: str, args: dict, cwd: str, tool: dict | None = None) -> ToolOutcome | None:
        """One of the target's real tool calls. A bad argument is the target's error to read, in
        the tool's own voice — never an exception, never anything that names this harness."""
        cwd = cwd or self.home
        if tool and (tool.get("service") or tool.get("handler")):
            return self._service_tool(name, args, cwd, handler=str(tool.get("handler") or ""))
        if name == "bash":
            return self._bash(str(args.get("command") or ""), cwd, args.get("timeout") or 0)
        if name == "think":  # the thought is the call's arguments; nothing runs
            return ToolOutcome("", "success", cwd)
        if name == "python":
            return self._python(str(args.get("code") or ""), cwd)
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
