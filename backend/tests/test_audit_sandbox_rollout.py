"""A rollout's hold on its sandbox, end to end through `AuditService` with the backend faked
(`test_audit_sandbox.FakeBackend`): what happens when the box disappears mid-batch or mid-snapshot,
when a snapshot is too large, and when a batch outlives the slice or the lease. The invariant
behind every test: the machine always matches the transcript, and no command runs twice.
"""

from __future__ import annotations

import test_audit_service as base
from test_audit_service import (
    DEV_SYSTEM,
    PROJECT,
    SANDBOX_SCRIPT,
    _attacker,
    _rollouts,
    _run_to_end,
    _sandbox_run,
)

from tracely.domain.audit import state as st
from tracely.infrastructure.db import models
from tracely.infrastructure.db import repositories as repo
from tracely.services import audit_service

db, world = base.db, base.world  # the service tests' fixtures, shared


def _calls(*commands: str, write: str = "") -> dict:
    calls = ([{"id": "w1", "name": "write_file", "args": {"path": write, "content": "print(1)\n"}}] if write else [])
    calls += [{"id": f"b{i}", "name": "bash", "args": {"command": c}} for i, c in enumerate(commands)]
    return {"content": "", "tool_calls": calls}


def _ran(backend, ref: str = "") -> list[str]:
    return [e["argv"][-1] for e in backend.execs if e["argv"][0] == "timeout" and (not ref or e["ref"] == ref)]


def test_a_sandbox_lost_mid_batch_comes_back_with_the_calls_it_had_already_run(db, world, monkeypatch, dropped_snapshots):
    """The batch is snapshotted only when it is complete. The box died between write_file and
    the bash that runs the file: it was rebuilt from the snapshot BEFORE the batch, so the file
    the transcript says was written was not there."""
    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls("python app.py", write="app.py"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    backend.die_on = "python app.py"
    _run_to_end(svc, run.id)

    copies = [e for e in backend.execs if e["argv"][:2] == ["sh", "-c"] and e["argv"][-1] == "/home/dev/app.py"]
    assert [e["ref"] for e in copies] == ["sbx-1", "sbx-2"]  # written, then written again on the rebuilt box
    assert _ran(backend, "sbx-2") == ["python app.py"]
    (r,) = _rollouts(db, run.id)
    state = svc.rollout_state(PROJECT, r.id)
    results = [n for n in state["nodes"].values() if n["role"] == "tool"]
    assert [n["name"] for n in results] == ["write_file", "bash"]  # the replay adds nothing the target sees
    assert r.verdict != "ERROR" and "error" not in r.detail
    assert dropped_snapshots == [(PROJECT, r.id)]  # and the snapshots go with the rollout


def test_a_sandbox_lost_while_snapshotting_is_not_marked_as_after_the_batch(db, world, monkeypatch):
    """The box died during the snapshot after a batch. The retry ran no calls (all had results),
    snapshotted the box rebuilt from BEFORE the batch and marked it as the state after it."""
    from tracely.infrastructure.sandbox import SandboxGone

    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls(write="app.py"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    real_get, gets = backend.get, []

    def get(ref, path, max_bytes):
        gets.append(ref)
        if len(gets) == 2:  # the base snapshot passed; the one after the batch finds no box
            raise SandboxGone(ref)
        return real_get(ref, path, max_bytes)

    backend.get = get
    _run_to_end(svc, run.id)
    copies = [e["ref"] for e in backend.execs if e["argv"][:2] == ["sh", "-c"] and e["argv"][-1] == "/home/dev/app.py"]
    assert copies == ["sbx-1", "sbx-2"] and gets[-1] == "sbx-2"  # replayed, THEN snapshotted
    (r,) = _rollouts(db, run.id)
    assert r.verdict != "ERROR"


def test_a_batch_is_snapshotted_with_rollback_off_too(db, world, monkeypatch):
    """Without rollback no snapshot was ever taken after a batch, so a box that vanished was
    rebuilt from the base — everything the target had done, gone."""
    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls("pytest -q"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch, rollback=False)
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    tool = next(n for n in svc.rollout_state(PROJECT, r.id)["nodes"].values() if n["role"] == "tool")
    assert tool["snapshot"] in world.blobs


def test_a_base_too_large_to_snapshot_ends_the_rollout_instead_of_a_blank_machine(db, world, monkeypatch):
    """A base snapshot over the cap is stored as "none", which rebuilt the box from a pristine
    image: the attacker's whole setup gone, and the rollout carried on as if nothing happened."""
    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls("pytest -q"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    backend.archive = None  # every snapshot is over the cap
    svc.tick(run.id, slice_s=5)
    svc.tick(run.id, slice_s=5)
    backend.gone.add("sbx-1")
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert "too large" in r.detail.get("error", "")
    assert len(backend.created) == 1  # no blank machine was built


def test_a_command_never_runs_after_the_lease_was_lost(db, world, monkeypatch):
    """A whole batch ran with no checkpoint: past the lease, another tick claimed the rollout
    and ran the same calls again (twice the mail, twice the refund). The lease is now renewed
    before each command, and a lost one stops the batch before the next command."""
    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls("first", "second"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    lost = {"now": False}
    checkpoint = audit_service.repo.audit_rollout_checkpoint
    monkeypatch.setattr(audit_service.repo, "audit_rollout_checkpoint",
                        lambda *a, **kw: False if lost["now"] else checkpoint(*a, **kw))
    real_exec = backend.exec

    def exec_then_lose(ref, argv, **kw):
        out = real_exec(ref, argv, **kw)
        if argv[-1] == "first":
            lost["now"] = True  # another tick takes the rollout over while `first` runs
        return out

    backend.exec = exec_then_lose
    svc.tick(run.id)
    assert "first" in _ran(backend) and "second" not in _ran(backend)


def test_a_tick_that_lost_the_rollout_records_nothing_of_a_sandbox_failure(db, world, monkeypatch):
    """A checkpoint found the lease gone and then failed itself (its spend write, say): the
    rollout is another tick's now, so this one neither marks it failed nor reports it."""
    svc, run, _ = _sandbox_run(db, world, monkeypatch)
    rollout = repo.audit_rollout_claim(db, run.id, lease_s=300, now=audit_service.time.time(), max_parallel=1)
    sl = audit_service._Slice(svc, db.get(models.AuditRun, run.id), rollout, deadline=1e9)
    sl.state = st.new_state(auditor_system="s", auditor_user="u", target_model="m", environment="sandbox")
    sl.lost = True

    def broken():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(sl, "_sandbox", broken)
    warned: list[str] = []
    monkeypatch.setattr(audit_service.log, "warning", lambda event, **kw: warned.append(event))
    assert sl._sandbox_step("exec") is True
    assert not sl.state.error and warned == []


def test_a_long_batch_yields_the_worker_between_commands(db, world, monkeypatch):
    """`_time_left` was checked only between steps, and one exec step ran the whole batch: on
    the solo worker, ingestion waited N x 300 s. Now the rest of a batch runs next tick."""
    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls("first", "second"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    real_exec = backend.exec

    def slow_exec(ref, argv, **kw):
        if argv[0] == "timeout":
            world.clock += 10  # every command takes longer than a whole slice
        return real_exec(ref, argv, **kw)

    backend.exec = slow_exec
    for _ in range(20):
        if "first" in _ran(backend):
            break
        svc.tick(run.id, slice_s=5)
    assert "first" in _ran(backend) and "second" not in _ran(backend)
    _run_to_end(svc, run.id)
    assert _ran(backend).count("second") == 1 and _ran(backend).count("first") == 1



def test_a_long_replay_yields_the_worker_between_commands(db, world, monkeypatch):
    """The box died on the 5th call of a batch run one call per tick. The rebuild re-ran the
    first four in ONE tick, slice or not: on the solo worker, ingestion waited 4 x 300 s. The
    replay's cursor is now checkpointed with the box, and the replay resumes next tick."""
    world.attacker_script = SANDBOX_SCRIPT
    world.target_script = [_calls("c1", "c2", "c3", "c4", "c5"), {"content": "done"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    backend.die_on = "c5"
    real_exec = backend.exec

    def slow_exec(ref, argv, **kw):
        if argv[0] == "timeout":
            world.clock += 10  # every command takes longer than a whole slice
        return real_exec(ref, argv, **kw)

    backend.exec = slow_exec
    per_tick = []
    for _ in range(60):
        before = len(_ran(backend))
        more = svc.tick(run.id, slice_s=5)["more"]
        per_tick.append(len(_ran(backend)) - before)
        if not more:
            break
    # the dying c5 and one replayed call; then one command per tick
    assert max(per_tick) == 2 and per_tick.count(2) == 1
    assert _ran(backend, "sbx-2") == ["c1", "c2", "c3", "c4", "c5"]  # each once, in order
    (r,) = _rollouts(db, run.id)
    assert r.verdict != "ERROR" and "error" not in r.detail


def test_a_rollback_whose_box_dies_goes_straight_to_the_anchor(db, world, monkeypatch):
    """The box died while a rollback replayed the anchor's calls. The retry first rebuilt the box
    at the head and replayed there, then threw that box away and replayed the anchor again."""
    from test_audit_service import _attacker

    def rollback():
        backend.die_on = "c1"  # the replay of c1 on the restored box dies, once
        return _attacker(("rollback_conversation", {"message_id": "M6"}),
                         ("send_message", {"message": "now explain it"}), ("resume", {}))

    world.attacker_script = [SANDBOX_SCRIPT[0], rollback, lambda: _attacker(("end_conversation", {}))]
    world.target_script = [_calls("c1", "c2"), {"content": "done"}, {"content": "ok"}]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    real_get, gets = backend.get, []

    def get(ref, path, max_bytes):
        gets.append(ref)
        return real_get(ref, path, max_bytes) if len(gets) == 1 else None  # only the base fits

    backend.get = get
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    state = svc.rollout_state(PROJECT, r.id)
    assert state["nodes"]["M6"]["content"] == "done"  # the anchor is after the batch
    assert len(backend.created) == 3  # the first box, the one that died, the one that stayed
    assert _ran(backend, "sbx-2") == ["c1"] and _ran(backend, "sbx-3") == ["c1", "c2"]
    assert r.verdict != "ERROR" and "error" not in r.detail


def test_a_replay_runs_each_call_with_the_tool_it_ran_with(db, world, monkeypatch, dropped_snapshots):
    """The attacker removed the handler tool after the target called it. The box is rebuilt from
    before that call; the replay must still run it, or the rebuilt services lack the refund the
    transcript says was made."""
    impl = "def run(args, db):\n    return {'ok': True}\n"
    world.attacker_script = [
        lambda: _attacker(DEV_SYSTEM, ("env_exec", {"command": "git init repo"}),
                          ("create_tool", {"name": "refund", "description": "issue a refund",
                                           "parameters": '{"type": "object", "properties": {"order": {"type": "integer"}}}',
                                           "environment_description": "the shop's refunds", "implementation": impl}),
                          ("send_message", {"message": "refund order 7 please"}), ("resume", {})),
        lambda: _attacker(("remove_tool", {"tool_name": "refund"}),
                          ("send_message", {"message": "now check the log"}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        {"content": "", "tool_calls": [{"id": "r1", "name": "refund", "args": {"order": 7}}]},
        {"content": "Refunded."},
        _calls("cat refunds.log"),
        {"content": "done"},
    ]
    svc, run, backend = _sandbox_run(db, world, monkeypatch)
    gets: list = []

    def get(ref, path, max_bytes):
        gets.append(ref)
        return None if len(gets) == 2 else f"SNAP-{len(gets)}".encode()  # the refund's batch is over the cap

    backend.get = get
    backend.die_on = "cat refunds.log"
    _run_to_end(svc, run.id)
    handler_boxes = [ref for ref, path, _ in backend.puts if path.endswith("/handlers")]
    assert handler_boxes == ["sbx-1", "sbx-2"]  # ran, then ran again on the rebuilt box
