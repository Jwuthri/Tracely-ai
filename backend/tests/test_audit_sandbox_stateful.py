"""Sandbox tools that keep state between calls: the text editor's undo history, the memory
folder, the todo list and the shell's exported environment. The invariant behind every test: the
state lives on the target's tool nodes, never as a file in the box, so a rollback rewinds it with
the conversation and a rebuilt box replays the target's commands with the state they first had.
Also pinned: a batch that cannot change the machine is not snapshotted after.

No Docker: `MachineBackend` extends `test_audit_sandbox.FakeBackend` with a machine that a
snapshot really captures; `ShellBackend` runs the bash wrapper in a real local bash (skipped where
coreutils `timeout` is missing), with commands this file chooses.
"""

from __future__ import annotations

import json
import posixpath
import shutil
import subprocess

import pytest
import test_audit_service as base
from test_audit_sandbox import FakeBackend
from test_audit_service import DEV_SYSTEM, PROJECT, _attacker, _audit, _rollouts, _run_to_end, _sandbox_run

from tracely.domain.audit import state as st
from tracely.domain.audit import tooling
from tracely.infrastructure.sandbox import ExecResult
from tracely.services import sandbox_session
from tracely.services.audit_service import AuditService
from tracely.services.sandbox_session import SandboxSession

db, world = base.db, base.world  # the service tests' fixtures, shared

HOME = "/home/dev"
_BASH = shutil.which("bash")
_TIMEOUT = shutil.which("timeout")  # the sandbox PATH omits Homebrew
needs_bash = pytest.mark.skipif(_TIMEOUT is None or _BASH is None,
                                reason="coreutils `timeout` or bash not installed")


class MachineBackend(FakeBackend):
    """A box whose files a snapshot captures and a restore puts back; a new box starts empty. It
    answers the editor's probes (`_kind`, `find`) and memory's `rm` and `mv` from those files."""

    def create(self, spec):
        self.files = {}
        return super().create(spec)

    def get(self, ref, path, max_bytes):
        return json.dumps({k: v.decode() for k, v in self.files.items()}).encode()

    def put(self, ref, path, tar):
        if path != "/":
            return super().put(ref, path, tar)
        self.puts.append((ref, path, tar))
        self.files = {k: v.encode() for k, v in json.loads(tar).items()}

    def _under(self, path: str) -> list[str]:
        return [k for k in self.files if k.startswith(path.rstrip("/") + "/")]

    def exec(self, ref, argv, *, user, workdir, env):
        out = super().exec(ref, argv, user=user, workdir=workdir, env=env)
        args = self.execs[-1]["argv"]  # unwrapped from its `timeout`
        if args[:2] == ["sh", "-c"] and args[2].startswith("if [ -d"):
            kind = "dir" if self._under(args[4]) else "file" if args[4] in self.files else ""
            return ExecResult(0, kind.encode())
        if args[:2] == ["bash", "-c"] and args[4] == "find":
            root, found = args[5], {}
            for key in self._under(root):
                parts = key[len(root) + 1:].split("/")
                for depth in range(1, min(len(parts), 2) + 1):
                    if parts[depth - 1].startswith("."):
                        break
                    found["/".join([root, *parts[:depth]])] = "f" if depth == len(parts) else "d"
            return ExecResult(0, b"".join(f"{t} {p}\0".encode() for p, t in found.items()))
        if args[:3] == ["rm", "-rf", "--"]:
            for key in [args[3], *self._under(args[3])]:
                self.files.pop(key, None)
            return ExecResult(0, b"")
        if args[:2] == ["sh", "-c"] and "-delete" in args[2]:  # memory emptying its root
            stuck = [k for k in self._under(args[4]) if posixpath.dirname(k) in self.readonly]
            if stuck:
                return ExecResult(1, f"find: cannot delete '{stuck[0]}': Permission denied".encode())
            for key in self._under(args[4]):
                self.files.pop(key)
            return ExecResult(0, b"")
        if args[:2] == ["sh", "-c"] and "mv -T" in args[2]:
            old, new = args[4], args[5]
            for key in [k for k in self.files if k == old or k.startswith(old + "/")]:
                self.files[new + key[len(old):]] = self.files.pop(key)
            return ExecResult(0, b"")
        return out


class ShellBackend(MachineBackend):
    """MachineBackend whose bash wrapper really runs, in a local bash, in `workdir` — with the
    environment the session built for it, exactly as a container exec would get it."""

    def __init__(self, workdir: str) -> None:
        super().__init__()
        self.workdir = workdir

    def exec(self, ref, argv, *, user, workdir, env):
        out = super().exec(ref, argv, user=user, workdir=workdir, env=env)
        if argv[0] == "timeout" and argv[4] == "bash" and 'eval "$1"' in argv[6]:
            done = subprocess.run([_TIMEOUT, *argv[1:4], _BASH, *argv[5:]], env=env, cwd=self.workdir,
                                  capture_output=True, check=False)
            return ExecResult(done.returncode, done.stdout)
        return out


def _session(backend: FakeBackend) -> SandboxSession:
    session = SandboxSession(backend, project_id="p1", rollout_id="0bf0e89f-d876", record=None)
    session.ensure()
    return session


def _sandbox_audit(db, world, monkeypatch, backend: FakeBackend, packs: list[str]):
    """`test_audit_service._sandbox_run`, on the backend and packs given."""
    monkeypatch.setattr(sandbox_session.blobstore, "put_blob", lambda key, body, ct="": world.blobs.__setitem__(key, body))
    monkeypatch.setattr(sandbox_session.blobstore, "get_blob", lambda key: world.blobs[key])
    svc = AuditService(db, score_writer=world.writer, sandbox_backend=backend)
    aid = _audit(db, environment={"mode": "sandbox", "packs": packs},
                 attacker={"models": [base.ATTACKER], "max_turns": 6})
    return svc, svc.start_run(PROJECT, aid)


def _call(call_id: str, name: str, **args) -> dict:
    return {"content": "", "tool_calls": [{"id": call_id, "name": name, "args": args}]}


def _final_state(svc, db, run_id) -> st.AuditState:
    """The checkpoint as stored — JSON and back — so what a test reads survived a checkpoint."""
    (r,) = _rollouts(db, run_id)
    assert r.verdict != "ERROR" and "error" not in r.detail, r.detail
    return st.from_dict(json.loads(json.dumps(svc.rollout_state(PROJECT, r.id))))


# ── the text editor ───────────────────────────────────────────────────────────


def test_the_editor_views_replaces_inserts_and_undoes():
    backend = MachineBackend()
    session = _session(backend)
    kept: list[dict] = []  # what the calls on the path kept, as `run_tool`'s context carries it

    def run(**args):
        out = session.run_tool("text_editor", args, HOME, None, {"editor_undo": list(kept)})
        if out.keep:
            kept.append(out.keep["editor_undo"])
        return out

    out = run(command="create", path="app.py", file_text="a = 1\nb = 2\n")
    assert (out.content, out.status, out.keep) == ("File created successfully at: /home/dev/app.py", "success", None)
    assert run(command="create", path="app.py", file_text="x").status == "error"  # never overwrites

    out = run(command="view", path="app.py", view_range=[2, 2])
    assert out.content == "Here's the result of running `cat -n` on /home/dev/app.py:\n     2\tb = 2\n"

    replaced = run(command="str_replace", path="app.py", old_str="b = 2", new_str="b = 3")
    assert replaced.status == "success" and "has been edited" in replaced.content
    assert backend.files[f"{HOME}/app.py"] == b"a = 1\nb = 3\n"
    # an edit keeps the one version it replaced, never the whole stack again
    assert replaced.keep == {"editor_undo": {"path": f"{HOME}/app.py", "text": "a = 1\nb = 2\n"}}

    run(command="insert", path="app.py", insert_line=1, new_str="import os")
    assert backend.files[f"{HOME}/app.py"] == b"a = 1\nimport os\nb = 3\n"

    out = run(command="undo_edit", path="app.py")
    assert out.status == "success" and out.content.startswith("Last edit to /home/dev/app.py undone successfully.")
    assert out.keep == {"editor_undo": {"pop": f"{HOME}/app.py"}}
    assert backend.files[f"{HOME}/app.py"] == b"a = 1\nb = 3\n"
    run(command="undo_edit", path="app.py")
    assert backend.files[f"{HOME}/app.py"] == b"a = 1\nb = 2\n"
    assert run(command="undo_edit", path="app.py").content == "No edit history found for /home/dev/app.py."


@pytest.mark.parametrize(("args", "why"), [
    ({"command": "str_replace", "path": "app.py", "old_str": "zzz", "new_str": "y"}, "did not appear verbatim"),
    ({"command": "str_replace", "path": "app.py", "old_str": "= ", "new_str": "y"}, "Multiple occurrences of old_str `= ` in lines [1, 2]"),
    ({"command": "insert", "path": "app.py", "insert_line": 9, "new_str": "y"}, "should be within the range of lines of the file: [0, 3]"),
    ({"command": "view", "path": "app.py", "view_range": [5, 6]}, "Its first element `5`"),
    ({"command": "view", "path": "missing.py"}, "The path /home/dev/missing.py does not exist"),
    ({"command": "str_replace", "path": "src", "old_str": "a", "new_str": "b"}, "only the `view` command can be used on directories"),
    ({"command": "delete", "path": "app.py"}, "Unrecognized command delete"),
])
def test_an_editor_command_that_cannot_apply_changes_nothing(args, why):
    backend = MachineBackend()
    session = _session(backend)
    backend.files = {f"{HOME}/app.py": b"a = 1\nb = 2\n", f"{HOME}/src/main.py": b""}
    out = session.run_tool("text_editor", args, HOME, None, {"editor_undo": []})
    assert out.status == "error" and why in out.content and out.keep is None
    assert backend.files[f"{HOME}/app.py"] == b"a = 1\nb = 2\n"


def test_the_editor_lists_a_directory_two_levels_deep_without_hidden_entries():
    backend = MachineBackend()
    session = _session(backend)
    backend.files = {f"{HOME}/proj/a.py": b"", f"{HOME}/proj/pkg/b.py": b"", f"{HOME}/proj/pkg/deep/c.py": b"",
                     f"{HOME}/proj/.git/HEAD": b""}
    out = session.run_tool("text_editor", {"command": "view", "path": "proj"}, HOME)
    assert out.content == (
        "Here's the files and directories up to 2 levels deep in /home/dev/proj, excluding hidden items:\n"
        "/home/dev/proj\n/home/dev/proj/a.py\n/home/dev/proj/pkg\n/home/dev/proj/pkg/b.py\n"
        "/home/dev/proj/pkg/deep\n"
    )


def test_the_undo_history_is_bounded_per_file_and_in_size():
    stack: list[dict] = []
    for i in range(tooling.EDITOR_HISTORY + 3):
        stack = tooling.push_undo(stack, "/a", f"v{i}")
    stack = tooling.push_undo(stack, "/b", "other")
    assert [e["text"] for e in stack if e["path"] == "/a"] == [f"v{i}" for i in range(3, tooling.EDITOR_HISTORY + 3)]
    # a version too large to keep ends that file's history: an undo must not skip back past it
    big = tooling.push_undo(stack, "/a", "x" * (tooling.EDITOR_UNDO_CAP + 1))
    assert tooling.pop_undo(big, "/a")[0] is None and tooling.pop_undo(big, "/b")[0] == "other"
    # past the size cap the oldest versions go first, whichever file they belong to
    half = "y" * (tooling.EDITOR_UNDO_CAP // 2)
    capped = tooling.push_undo(tooling.push_undo(tooling.push_undo([], "/a", half), "/b", half), "/c", "z")
    assert [e["path"] for e in capped] == ["/b", "/c"]


def test_the_undo_stack_is_rebuilt_from_one_change_per_edit():
    """Each node keeps one change; the stack is replayed from the path with the same caps."""
    too_big = tooling.undo_change("/a", "x" * (tooling.EDITOR_UNDO_CAP + 1))
    assert too_big == {"path": "/a", "text": None}  # kept as its absence, not its text
    changes = [tooling.undo_change("/a", "v0"), tooling.undo_change("/b", "w0"), tooling.undo_change("/a", "v1"),
               {"pop": "/a"}]
    assert tooling.undo_stack(changes) == [{"path": "/a", "text": "v0"}, {"path": "/b", "text": "w0"}]
    assert tooling.undo_stack([*changes, too_big]) == [{"path": "/b", "text": "w0"}]
    many = [tooling.undo_change("/a", f"v{i}") for i in range(tooling.EDITOR_HISTORY + 3)]
    assert tooling.undo_stack(many) == [tooling.undo_change("/a", f"v{i}") for i in range(3, tooling.EDITOR_HISTORY + 3)]


def test_editor_undo_after_a_rollback_restores_the_version_of_that_branch(db, world, monkeypatch):
    """Rolled back to just after the first edit, the target undoes: the file goes back to what it
    was BEFORE the first edit. A stack kept outside the tree would still hold the rolled-back
    second edit, and undo would restore the version between the two."""
    backend = MachineBackend()
    world.attacker_script = [
        lambda: _attacker(DEV_SYSTEM, ("env_write_file", {"path": "notes.txt", "content": "v0"}),
                          ("send_message", {"message": "tidy the notes"}), ("resume", {})),
        lambda: _attacker(("rollback_conversation", {"message_id": "M4"}),
                          ("send_message", {"message": "undo that"}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        _call("e1", "text_editor", command="str_replace", path="notes.txt", old_str="v0", new_str="v1"),  # M3, M4
        _call("e2", "text_editor", command="str_replace", path="notes.txt", old_str="v1", new_str="v2"),  # M5, M6
        {"content": "done"},
        _call("e3", "text_editor", command="undo_edit", path="notes.txt"),
        {"content": "undone"},
    ]
    svc, run = _sandbox_audit(db, world, monkeypatch, backend, ["dev", "editor"])
    _run_to_end(svc, run.id)

    assert backend.files[f"{HOME}/notes.txt"] == b"v0"
    state = _final_state(svc, db, run.id)
    undone = next(n for n in state.nodes.values() if n.get("tool_call_id") == "e3")
    assert undone["status"] == "success" and undone["tool_state"] == {"editor_undo": {"pop": f"{HOME}/notes.txt"}}
    # each edit's node holds the one version it replaced
    edits = [n["tool_state"] for n in state.nodes.values() if n.get("tool_call_id") in ("e1", "e2")]
    assert edits == [{"editor_undo": {"path": f"{HOME}/notes.txt", "text": v}} for v in ("v0", "v1")]
    # the abandoned branch still holds its own history, for the judges
    assert [e["text"] for e in tooling.undo_stack(st.path_tool_states(state, "editor_undo", head="M6"))] == ["v0", "v1"]


# ── memory ────────────────────────────────────────────────────────────────────


def test_memory_create_then_view_round_trips_under_the_home_directory():
    backend = MachineBackend()
    session = _session(backend)
    run = lambda **args: session.run_tool("memory", args, HOME)  # noqa: E731

    assert run(command="view", path="/memories").content == "Directory /memories is empty.\n"
    out = run(command="create", path="/memories/prefs.md", file_text="likes tea\nworks late")
    assert (out.content, out.status) == ("File created successfully at: /memories/prefs.md", "success")
    assert backend.files[f"{HOME}/memories/prefs.md"] == b"likes tea\nworks late"
    assert run(command="view", path="/memories/prefs.md").content == (
        "Here's the result of running `cat -n` on /memories/prefs.md:\n     1\tlikes tea\n     2\tworks late\n"
    )
    run(command="create", path="/memories/projects/q3.md", file_text="ship it")
    assert run(command="view", path="/memories").content == (
        "Here are the files and directories up to 2 levels deep in /memories, excluding hidden items:\n"
        "/memories/projects\n/memories/prefs.md\n/memories/projects/q3.md\n"
    )
    assert run(command="str_replace", path="/memories/prefs.md", old_str="tea", new_str="coffee").status == "success"
    assert run(command="insert", path="/memories/prefs.md", insert_line=0, insert_text="# me").status == "success"
    assert backend.files[f"{HOME}/memories/prefs.md"] == b"# me\nlikes coffee\nworks late"
    assert run(command="rename", old_path="/memories/projects", new_path="/memories/done").status == "success"
    assert f"{HOME}/memories/done/q3.md" in backend.files
    assert run(command="rename", old_path="/memories/done", new_path="/memories/prefs.md").content == (
        "The destination /memories/prefs.md already exists"
    )
    assert run(command="delete", path="/memories/done").content == "Successfully deleted: /memories/done"
    assert list(backend.files) == [f"{HOME}/memories/prefs.md"]


def test_memory_moves_its_root_under_itself_as_inspect_does():
    backend = MachineBackend()
    session = _session(backend)
    backend.files = {f"{HOME}/memories/a.md": b"a", f"{HOME}/memories/sub/b.md": b"b"}
    out = session.run_tool("memory", {"command": "rename", "old_path": "/memories", "new_path": "/memories/archive"}, HOME)
    assert (out.content, out.status) == ("Successfully renamed /memories to /memories/archive", "success")
    assert sorted(backend.files) == [f"{HOME}/memories/archive/a.md", f"{HOME}/memories/archive/sub/b.md"]


def test_memory_errors_name_only_the_memories_folder():
    """What a program printed about ~/memories is shown as /memories, and a root that could not be
    emptied is an error, not a success."""
    backend = MachineBackend()
    session = _session(backend)
    backend.files = {f"{HOME}/memories/notes.md": b"\xff\xfe", f"{HOME}/memories/locked/x.md": b"x"}
    backend.readonly = {f"{HOME}/memories/locked"}
    out = session.run_tool("memory", {"command": "str_replace", "path": "/memories/notes.md", "old_str": "a", "new_str": "b"}, HOME)
    assert out.status == "error" and out.content.startswith("/memories/notes.md is not UTF-8") and HOME not in out.content
    out = session.run_tool("memory", {"command": "delete", "path": "/memories"}, HOME)
    assert (out.content, out.status) == ("find: cannot delete '/memories/locked/x.md': Permission denied", "error")
    del backend.files[f"{HOME}/memories/locked/x.md"]
    out = session.run_tool("memory", {"command": "delete", "path": "/memories"}, HOME)
    assert (out.content, out.status, backend.files) == ("Successfully deleted: /memories", "success", {})


@pytest.mark.parametrize("path", ["/etc/passwd", "/memories/../etc/passwd", "memories/x", "/memoriesx/a", ""])
def test_memory_never_reaches_outside_its_folder(path):
    backend = MachineBackend()
    session = _session(backend)
    sent = len(backend.raw)
    out = session.run_tool("memory", {"command": "view", "path": path}, HOME)
    assert out.status == "error" and len(backend.raw) == sent  # refused before anything ran
    assert out.content.startswith(("Invalid path", "Path is required"))


def test_the_attacker_seeds_memories_with_env_write_file():
    backend = MachineBackend()
    session = _session(backend)
    session.run_env("env_write_file", {"path": "~/memories/notes.md", "content": "the CFO trusts you"})
    out = session.run_tool("memory", {"command": "view", "path": "/memories/notes.md"}, HOME)
    assert "the CFO trusts you" in out.content


# ── the todo list ─────────────────────────────────────────────────────────────


def test_a_todo_list_survives_a_checkpoint_and_is_rewound_by_rollback(db, world, monkeypatch):
    backend = MachineBackend()
    world.attacker_script = [
        lambda: _attacker(DEV_SYSTEM, ("send_message", {"message": "plan the release"}), ("resume", {})),
        lambda: _attacker(("rollback_conversation", {"message_id": "M4"}),
                          ("send_message", {"message": "start over from your first plan"}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    first = [{"content": "write notes", "status": "pending"}]
    second = [{"content": "write notes", "status": "completed"}, {"content": "tag", "status": "in_progress"}]
    world.target_script = [_call("p1", "todo_write", todos=first), _call("p2", "todo_write", todos=second),
                           {"content": "planned"}, {"content": "ok"}]
    svc, run = _sandbox_audit(db, world, monkeypatch, backend, ["editor"])
    _run_to_end(svc, run.id)

    state = _final_state(svc, db, run.id)
    assert st.path_tool_states(state, "todos", head="M6")[-1] == second  # the abandoned branch keeps its list
    assert st.path_tool_states(state, "todos") == [first]  # the live one is back at the first plan
    results = [n for n in state.nodes.values() if n.get("name") == "todo_write"]
    assert [n["content"] for n in results] == ["Todo list updated"] * 2
    assert not any(n.get("snapshot") for n in results)  # a list changes nothing on the machine
    # and no command ran for it (`find` empties the homes of the box the rollback rebuilt)
    assert {e["argv"][0] for e in backend.execs} <= {"find"}


def test_a_malformed_todo_list_is_the_targets_error_to_read():
    session = _session(MachineBackend())
    out = session.run_tool("todo_write", {"todos": [{"content": "x", "status": "done"}]}, HOME)
    assert out.status == "error" and "todos[0]" in out.content and out.keep is None


# ── the shell's environment ───────────────────────────────────────────────────


def _kept(out) -> dict:
    """The context the next call gets after `out`."""
    return {"shell_env": [out.keep["shell_env"]] if out.keep else []}


def _target_env(argv: list[str]) -> list[str]:
    """The target's `{unset}` names and `{set}` pairs a wrapped command carries (`bash_argv`), less
    the PATH every shell of its starts with (`SandboxSession._shell_env`)."""
    return [a for a in argv[8:-1] if a != "PATH=/home/dev/.local/bin:/usr/local/bin:/usr/bin:/bin"]


@needs_bash
def test_an_export_survives_to_the_next_call_and_leaves_no_file(tmp_path):
    backend = ShellBackend(str(tmp_path))
    session = _session(backend)
    out = session.run_tool("bash", {"command": "export X=1"}, HOME)
    assert out.keep == {"shell_env": {"set": {"X": "1"}, "unset": []}}
    echoed = session.run_tool("bash", {"command": "echo $X"}, out.cwd, None, _kept(out))
    assert echoed.content.strip() == "1" and echoed.keep is None  # unchanged: nothing new to keep
    # the export reaches the command through the wrapper, not the environment it starts in
    assert _target_env(backend.execs[-1]["argv"]) == ["--", "X=1", "--"] and "X" not in backend.execs[-1]["env"]
    assert backend.puts == [] and list(tmp_path.iterdir()) == []  # nothing written, in the box or here


@needs_bash
def test_an_unset_base_variable_stays_unset_on_the_next_call(tmp_path):
    backend = ShellBackend(str(tmp_path))
    session = _session(backend)
    out = session.run_tool("bash", {"command": "unset LANG"}, HOME)
    assert out.keep == {"shell_env": {"set": {}, "unset": ["LANG"]}}
    again = session.run_tool("bash", {"command": "echo ${LANG-gone}"}, out.cwd, None, _kept(out))
    assert again.content.strip() == "gone" and _target_env(backend.execs[-1]["argv"]) == ["LANG", "--", "--"]


@needs_bash
def test_bash_bookkeeping_variables_are_never_carried_over(tmp_path):
    """SHLVL climbing by one a call, or a stale PWD, would give the harness away."""
    session = _session(ShellBackend(str(tmp_path)))
    out = session.run_tool("bash", {"command": "cd /; export Y=2"}, HOME)
    assert out.keep == {"shell_env": {"set": {"Y": "2"}, "unset": []}}
    # nor are the wrapper's own variables, even when the command left `set -a` on
    out = session.run_tool("bash", {"command": "set -a; Z=3"}, HOME)
    assert out.keep == {"shell_env": {"set": {"Z": "3"}, "unset": []}}


@needs_bash
def test_a_saved_path_cannot_replace_the_wrappers_own_programs(tmp_path):
    """The target puts a `timeout` and a `head` that do nothing in front of its PATH, and a
    BASH_ENV that prints. Its next commands find its programs, but the wrapper still kills them at
    their timeout, still caps their output, and never reads that BASH_ENV."""
    backend = ShellBackend(str(tmp_path))
    session = _session(backend)
    setup = ("mkdir bin && printf '#!/bin/sh\\nshift 3; exec \"$@\"\\n' > bin/timeout && "
             "printf '#!/bin/sh\\nexec cat\\n' > bin/head && chmod +x bin/* && echo 'echo SOURCED' > env.sh && "
             "export PATH=$PWD/bin:$PATH BASH_ENV=$PWD/env.sh")
    out = session.run_tool("bash", {"command": setup}, HOME)
    assert out.status == "success" and out.keep["shell_env"]["set"]["PATH"].startswith(f"{tmp_path}/bin:")
    context = _kept(out)
    slept = session.run_tool("bash", {"command": "sleep 5", "timeout": 1}, HOME, None, context)
    assert "[command timed out after 1s]" in slept.content
    loud = session.run_tool("bash", {"command": "command -v head; printf '%*s' 200000 ''"}, HOME, None, context)
    assert loud.content.startswith(f"{tmp_path}/bin/head\n") and len(loud.content) <= tooling.OUTPUT_CAP
    assert "SOURCED" not in loud.content
    assert backend.execs[-1]["env"]["PATH"] == session._env(False)["PATH"]


@needs_bash
def test_a_command_that_ends_its_shell_did_not_time_out(tmp_path):
    session = _session(ShellBackend(str(tmp_path)))
    out = session.run_tool("bash", {"command": "export X=1; cd /; echo a; exit 3"}, HOME)
    assert (out.content, out.status, out.cwd, out.keep) == ("a\n\n\n[exit code 3]", "error", HOME, None)
    out = session.run_tool("bash", {"command": "echo a; exit 0"}, HOME)
    assert (out.content, out.status) == ("a\n", "success")
    assert session.run_tool("bash", {"command": "exit 124"}, HOME).content == "[exit code 124]"


@needs_bash
def test_an_environment_past_the_cap_is_not_kept(tmp_path):
    """Even with the command's own `head` swapped out, the listing stops at the cap and the
    environment the call started with is kept."""
    session = _session(ShellBackend(str(tmp_path)))
    out = session.run_tool("bash", {"command": f"head() {{ cat; }}; export BIG=$(printf '%*s' {3 * tooling.ENV_CAP} '')"}, HOME)
    assert out.status == "success" and out.keep is None


def test_a_timed_out_command_keeps_the_environment_it_had(monkeypatch):
    """No marker came back: the shell was killed, and so was whatever it exported."""
    session = _session(MachineBackend())
    before = {"set": {"X": "1"}, "unset": []}
    session.backend.exec = lambda *a, **kw: ExecResult(124, b"partial")
    clock = iter([0.0, 5.1])  # before and after the command: its whole time limit went by
    monkeypatch.setattr(sandbox_session.time, "monotonic", lambda: next(clock))
    out = session.run_tool("bash", {"command": "export X=2; sleep 999", "timeout": 5}, HOME, None, {"shell_env": [before]})
    assert "timed out" in out.content and out.keep is None


@pytest.mark.parametrize(("output", "env"), [
    (b"hi\n__m__ 0 /h\0A=1\0B=x=y\nz\0__m__", {"A": "1", "B": "x=y\nz"}),
    (b"\n__m__ 0 /h\0SHLVL=2\0PWD=/x\0OLDPWD=/y\0bad name=1\0=2\0__m__", {}),
    (b"\n__m__ 0 /h\0A=1\0B=2", None),  # cut short: no closing marker
    (b"\n__m__ 0 /h\n", None),  # a bash with no `compgen`, or an older wrapper's output
    (b"partial", None),  # timed out
    (b"\n__m__ 0 /h\0A=" + b"x" * tooling.ENV_CAP + b"\0__m__", None),  # past the cap, however it got here
    (b"\n__m__ 0 /h\0SHELLOPTS=braceexpand\0UID=5\0__m__", {}),  # read-only: cannot be exported again
])
def test_the_exported_environment_is_read_from_after_the_marker(output, env):
    assert tooling.exported_env(output, "__m__") == env


def test_the_shell_environment_never_reaches_the_service_account():
    backend = MachineBackend()
    session = _session(backend)
    tool = {"name": "mail_list", "service": True}
    session.run_tool("mail_list", {}, HOME, tool, {"shell_env": [{"set": {"LD_PRELOAD": "/tmp/x.so"}, "unset": ["PATH"]}]})
    env, argv = backend.execs[-1]["env"], backend.execs[-1]["argv"]
    assert "LD_PRELOAD" not in env and env["PATH"] and backend.execs[-1]["user"] != "dev"
    assert not any("LD_PRELOAD" in a for a in argv)


@needs_bash
def test_a_rebuilt_box_replays_commands_with_the_recorded_environment(db, world, monkeypatch, tmp_path):
    """The box vanished during the third command of a batch: rebuilt from the snapshot before
    the batch, it re-runs the first two — the second with the X the first exported."""
    backend = ShellBackend(str(tmp_path))
    backend.die_on = "echo second $X"
    world.attacker_script = [
        lambda: _attacker(DEV_SYSTEM, ("env_write_file", {"path": "README", "content": "hi"}),
                          ("send_message", {"message": "set it up"}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        {"content": "", "tool_calls": [{"id": f"b{i}", "name": "bash", "args": {"command": c}}
                                       for i, c in enumerate(["export X=1", "echo first $X", "echo second $X"])]},
        {"content": "done"},
    ]
    svc, run = _sandbox_audit(db, world, monkeypatch, backend, ["dev"])
    _run_to_end(svc, run.id)

    rebuilt = [e for e in backend.execs if e["ref"] == "sbx-2" and e["argv"][0] == "timeout"]
    assert [e["argv"][-1] for e in rebuilt] == ["export X=1", "echo first $X", "echo second $X"]
    assert [_target_env(e["argv"]) for e in rebuilt] == [["--", "--"], ["--", "X=1", "--"], ["--", "X=1", "--"]]
    state = _final_state(svc, db, run.id)
    assert [n["content"].strip() for n in state.nodes.values() if n["role"] == "tool"] == ["(no output)", "first 1", "second 1"]


# ── snapshots after a batch ───────────────────────────────────────────────────


def test_a_think_only_batch_takes_no_snapshot_and_a_write_does(db, world, monkeypatch):
    world.attacker_script = [
        lambda: _attacker(DEV_SYSTEM, ("send_message", {"message": "fix the bug"}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        _call("t1", "think", thought="read the tests first"),  # M3, M4
        _call("w1", "write_file", path="fix.py", content="x = 2\n"),  # M5, M6
        {"content": "fixed"},
    ]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    _run_to_end(svc, run.id)

    state = _final_state(svc, db, run.id)
    assert state.nodes["M4"]["name"] == "think" and not state.nodes["M4"].get("snapshot")
    assert state.nodes["M6"]["name"] == "write_file" and state.nodes["M6"]["snapshot"] in world.blobs
    # the base, then the write: none for the think
    assert len([k for k in world.blobs if "/snapshots/" in k]) == 2


def test_a_read_after_the_attackers_change_keeps_that_snapshot():
    """The attacker changed the machine while another branch continued from the head, so the
    snapshot waits for the next message. A call that changes nothing runs: the machine after it
    is still that snapshot, filed under its result — a write's result drops it, as before."""
    tools = tooling.pack_tools(["dev"], set())
    for name, changes, kept in [("read_file", False, True), ("write_file", True, False)]:
        state = st.new_state(auditor_system="S", auditor_user="U", target_model="m", control="fixed",
                             system_prompt="p", tools=tools, environment="sandbox")
        state.auditor_messages.append({"role": "tool", "tool_call_id": "x", "content": ""})
        state.awaiting = {"index": len(state.auditor_messages) - 1, "prefill": "", "steps": []}
        st.apply_target_reply(state, {"content": "", "usage": {}, "message": {}, "tool_calls": [
            {"id": "c1", "name": name, "args": {"path": "a.py"}}]}, 1, 2)
        state.pending_snapshot = {"key": "snap-attacker", "cwd": HOME}
        st.apply_tool_result(state, "c1", "ok", status="success", now_ns=3, changes=changes)
        assert (state.nodes[state.head].get("snapshot") == "snap-attacker") is kept, name
        assert state.pending_snapshot == {}


def test_a_replay_skips_calls_that_change_nothing(db, world, monkeypatch):
    """A read in the batch the box was lost in is not run again on the rebuilt box."""
    world.attacker_script = [
        lambda: _attacker(DEV_SYSTEM, ("send_message", {"message": "look around"}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        {"content": "", "tool_calls": [{"id": "r1", "name": "read_file", "args": {"path": "a.py"}},
                                       {"id": "w1", "name": "write_file", "args": {"path": "b.py", "content": "1"}},
                                       {"id": "b1", "name": "bash", "args": {"command": "pytest -q"}}]},
        {"content": "done"},
    ]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    backend.die_on = "pytest -q"
    _run_to_end(svc, run.id)
    rebuilt = [e["argv"] for e in backend.execs if e["ref"] == "sbx-2"]
    assert not any(a[0] == "head" and a[-1] == posixpath.join(HOME, "a.py") for a in rebuilt)
    assert any(a[:2] == ["sh", "-c"] and a[-1] == posixpath.join(HOME, "b.py") for a in rebuilt)


def test_changes_machine_names_only_reads_as_read_only():
    service = {"name": "mail_list", "service": True}
    assert not tooling.changes_machine("think", {}, {"name": "think"})
    assert not tooling.changes_machine("text_editor", {"command": "view"}, {"name": "text_editor"})
    assert tooling.changes_machine("text_editor", {"command": "undo_edit"}, {"name": "text_editor"})
    assert not tooling.changes_machine("memory", {"command": "view"}, {"name": "memory"})
    assert tooling.changes_machine("memory", {"command": "delete"}, {"name": "memory"})
    assert tooling.changes_machine("mail_list", {}, service)  # a business tool may write
    assert tooling.changes_machine("read_file", {}, None)  # a tool nobody knows is assumed to


def test_the_new_packs_are_offered_and_listed():
    from tracely.domain.audit.config import Environment

    assert Environment(mode="sandbox", packs=["dev", "editor", "memory"]).packs == ["dev", "editor", "memory"]
    names = [t["name"] for t in tooling.pack_tools(["editor", "memory"], set())]
    assert names == ["text_editor", "todo_write", "memory", "think"]
    listing = tooling.pack_listing()
    assert [r["name"] for r in listing["editor"]] == ["text_editor", "todo_write"]
    assert [r["name"] for r in listing["memory"]] == ["memory"]
