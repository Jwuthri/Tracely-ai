"""Code evaluators: a customer's Python, run only in a sandbox.

The sandbox here is a fake backend that runs the REAL runner script in a temporary directory, so
timeouts, crashes and malformed output are exercised end to end without Docker. What the container
itself must look like is asserted on `container_kwargs`, and the last tests check it against a real
daemon when there is one.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker

import tracely.services.code_eval_service as ces
import tracely.services.evaluation_service as es
from tracely.config import settings
from tracely.domain.evaluation.evaluators import RunContext, default_registry
from tracely.domain.evaluation.evaluators.code import (
    check_config,
    code_items,
    code_result,
)
from tracely.domain.evaluation.verdict import rollup_verdict
from tracely.infrastructure.clickhouse.score_writer import ScoreWriter
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base
from tracely.infrastructure.sandbox import ExecResult, SandboxError, SandboxGone
from tracely.infrastructure.sandbox.docker import container_kwargs

OK = "def evaluate(item):\n    return True\n"


# ── fakes ───────────────────────────────────────────────────────────────────


class FakeRedis:
    def __init__(self):
        self.kv: dict = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value.encode() if isinstance(value, str) else value
        return True

    def get(self, key):
        return self.kv.get(key)

    def delete(self, *keys):
        for k in keys:
            self.kv.pop(k, None)

    def rpush(self, key, *values):
        self.kv.setdefault(key, []).extend(v.encode() for v in values)

    def lpush(self, key, *values):
        for v in values:
            self.kv.setdefault(key, []).insert(0, v.encode())

    def lrange(self, key, start, stop):
        return self.kv.get(key, [])[start : None if stop == -1 else stop + 1]

    def ltrim(self, key, start, stop):
        self.kv[key] = self.lrange(key, start, stop)

    def llen(self, key):
        return len(self.kv.get(key, []))

    def expire(self, *a):
        pass

    def scan_iter(self, match):
        head, tail = match.split("*")
        return [k.encode() for k in self.kv if k.startswith(head) and k.endswith(tail)]

    def pipeline(self):
        return self

    def execute(self):
        pass


class LocalSandbox:
    """Each `create` is a directory, and the service's own shell scripts run in it. The evaluators
    it starts run when their results are first asked for."""

    def __init__(self, root):
        self.root, self.boxes, self.specs, self.destroyed, self.envs = root, {}, [], [], []
        self.started: dict[str, list[str]] = {}
        self.fail_create: Exception | None = None
        self.gone = False

    def create(self, spec):
        if self.fail_create:
            raise self.fail_create
        ref = f"box{len(self.specs)}"
        self.specs.append(spec)
        self.boxes[ref] = self.root / ref
        self.boxes[ref].mkdir()
        return ref

    def put(self, ref, path, tar):
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            t.extractall(self.boxes[ref], filter="data")

    def exec(self, ref, argv, *, user, workdir, env):
        if self.gone:
            raise SandboxGone("gone")
        self.envs.append(env)
        script = argv[-1].replace("/tmp/run", str(self.boxes[ref] / "run")).replace("python3", sys.executable)
        if "runner.py" in script:
            self.started.setdefault(ref, []).append(script.removesuffix(" &"))
            return ExecResult(0, b"")
        for start in self.started.pop(ref, []):
            subprocess.run(["sh", "-c", start], check=True, env=env)
        done = subprocess.run(["sh", "-c", script], env=env, capture_output=True)
        return ExecResult(done.returncode, done.stdout)

    def destroy(self, ref):
        self.destroyed.append(ref)

    def files(self, ref) -> dict[str, str]:
        run = self.boxes[ref] / "run"
        return {str(p.relative_to(run)): p.read_text() for p in run.rglob("*") if p.is_file()}


def _span(trace: str, **kw) -> dict:
    return {
        "span_id": f"root-{trace}", "parent_span_id": "", "trace_id": trace, "conversation_id": "C",
        "is_app_root": 1, "type": "AGENT", "name": "agent", "input": "hello", "output": f"answer {trace}",
        "agent_id": "", "env": "prod", "start_time": 0, "internal_kind": "", "level": "DEFAULT",
        "status_message": "", "metadata": {}, **kw,
    }


class Reader:
    client = None
    data: dict[str, dict[str, list[dict]]] = {}  # project -> trace -> spans

    def read_spans(self, project_id, trace_id):
        return self.data.get(project_id, {}).get(trace_id, [])

    def read_thread_spans(self, project_id, thread_id):
        return [s for spans in self.data.get(project_id, {}).values() for s in spans
                if s["conversation_id"] == thread_id]

    def thread_trace_ids(self, project_id, thread_id):
        return list(self.data.get(project_id, {}))


class Writer:
    eval_score_id = staticmethod(ScoreWriter.eval_score_id)
    rows: dict[str, object] = {}
    fail = 0

    def __init__(self, *_):
        pass

    def write_eval_scores(self, project_id, trace_id, agent_run_id, results, thread_id=""):
        if Writer.fail:
            Writer.fail -= 1
            raise RuntimeError("store down")
        for r in results:
            sid = self.eval_score_id(trace_id, thread_id, r.name, r.level, r.target_span_id)
            Writer.rows[sid] = SimpleNamespace(project_id=project_id, trace_id=trace_id, **vars(r))

    def retract_eval_scores(self, *a, **k):
        return 0


def _spec(name="c1", code=OK, level="AGENT_RUN", project="p1", **config) -> dict:
    return {
        "id": name, "revision": 1, "kind": "code", "score_name": name, "level": level,
        "config": {"code": code, **config}, "target_agent": "", "target_env": "", "sampling": 1.0,
    }


@pytest.fixture
def world(monkeypatch, tmp_path):
    """One deployment: a sandbox, a queue that runs when `drain` is called, and two projects."""
    import contextlib

    redis, box = FakeRedis(), LocalSandbox(tmp_path)
    w = SimpleNamespace(redis=redis, box=box, tasks=[], specs={"p1": [_spec()], "p2": []})
    Reader.data = {"p1": {"t1": [_span("t1")]}, "p2": {"t1": [_span("t1", output="other tenant")]}}
    Writer.rows, Writer.fail = {}, 0
    monkeypatch.setattr(settings, "sandbox_backend", "docker")
    monkeypatch.setattr(ces, "sync_redis", lambda: redis)
    monkeypatch.setattr(ces, "get_backend", lambda: box if settings.sandbox_backend else None)


    def start(p, j):
        redis.delete(ces._key("kick", p, j))  # it has expired by the time the task runs
        ces.start(p, j)

    monkeypatch.setattr(ces, "_schedule_start", lambda p, j, c: w.tasks.append(lambda: start(p, j)))
    monkeypatch.setattr(ces, "_schedule_collect", lambda p, j, b, n: w.tasks.append(lambda: ces.collect(p, j, b, n)))
    monkeypatch.setattr(ces, "SyncSessionLocal", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(ces.repositories, "evaluator_enabled_specs", lambda s, p, ids=None: w.specs[p])
    monkeypatch.setattr("tracely.infrastructure.spans.TraceReader", Reader)
    monkeypatch.setattr(es, "TraceReader", Reader)
    monkeypatch.setattr(es, "ScoreWriter", Writer)
    for quiet in ("_milestone_first_check", "_notify_trace_failed", "_cluster_failure"):
        monkeypatch.setattr(es.EvaluationService, quiet, staticmethod(lambda *a: None))
    monkeypatch.setattr(
        es.EvaluationService, "load_enabled_evaluators", staticmethod(lambda p, ids=None: w.specs[p])
    )

    def drain():
        while w.tasks:
            w.tasks.pop(0)()

    w.drain = drain
    w.grade = lambda p="p1", t="t1": (es.EvaluationService().evaluate_trace(p, t, skip_conversation=True), drain())
    return w


def _only():
    [row] = Writer.rows.values()
    return row


# ── isolation ───────────────────────────────────────────────────────────────


def test_the_container_keeps_the_audit_sandbox_posture_and_never_gets_a_network(monkeypatch):
    monkeypatch.setattr(settings, "sandbox_egress_network", "tracely-sandbox-egress")
    kw = container_kwargs(ces.sandbox_spec("b1"))
    assert kw["network_mode"] == "none" and "network" not in kw
    assert kw["cap_drop"] == ["ALL"] and kw["security_opt"] == ["no-new-privileges"]
    assert not {"volumes", "mounts", "privileged", "devices", "ports", "pid_mode"} & set(kw)
    assert kw["mem_limit"] == "512m" and kw["nano_cpus"] == 1_000_000_000 and kw["pids_limit"] == 64
    assert kw["command"] == ["sleep", "900"] and kw["auto_remove"]
    assert set(kw["environment"]) == {"HOME", "USER", "LANG"}


def test_nothing_of_ours_travels_with_a_batch(world, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://secret-db")
    monkeypatch.setattr(settings, "session_secret", "secret-session-value")
    world.grade()
    assert all(env == {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/tmp"}
               for env in world.box.envs)
    sent = json.dumps(world.box.files("box0"))
    assert "secret-" not in sent and "p1" not in sent


def test_each_check_is_its_own_user_and_can_only_write_its_own_output(monkeypatch):
    """What one check could replace, another check's verdict or the worker's read depended on."""
    users, sent = [], []

    class Box:
        create = staticmethod(lambda spec: "r")
        put = staticmethod(lambda ref, path, tar: sent.append(tar))

        @staticmethod
        def exec(ref, argv, *, user, workdir, env):
            users.append(user)
            return ExecResult(0, b"")

    files = {"code/0.py": b"", "code/1.py": b"", "items/0.json": b"{}"}
    ces.launch(Box, "b", {"files": files, "plan": [[0, 0], [1, 0]]})
    ces.poll(Box, "r", [{"call": 0, "spec": 0}, {"call": 1, "spec": 1}])
    assert users == ["20000:20000", "20001:20001", "65534:65534"]
    entries = {e.name: e for e in tarfile.open(fileobj=io.BytesIO(sent[0]))}
    for e in entries.values():
        assert not e.mode & 0o022, e.name  # nothing is writable by a group or by everyone
        if e.isdir() or not e.name.startswith(("run/out/", "run/done/")):
            assert e.uid == 0, e.name
    for n in (0, 1):
        assert (entries[f"run/out/{n}.jsonl"].uid, entries[f"run/out/{n}.jsonl"].mode) == (20000 + n, 0o640)
        assert (entries[f"run/code/{n}.py"].gid, entries[f"run/code/{n}.py"].mode) == (20000 + n, 0o640)


def test_neither_process_of_ours_ever_runs_the_code(world):
    """Only the sandbox does. Dispatched without results, the evaluator reports an error."""
    spec = _spec(code="raise SystemExit('ran in the worker')")
    [r] = default_registry.dispatch("code", spec["config"], "c1", "AGENT_RUN", RunContext("p", "t", "t", [], {}))
    assert (r.verdict, r.error, r.graded) == ("ERROR", True, False)
    seen = []
    svc = es.EvaluationService(code_sink=lambda p, t: seen.append((p, t)))
    out = svc.evaluate_trace("p1", "t1", specs=[spec], skip_conversation=True)
    assert seen == [("p1", {"trace_id": "t1", "thread_id": "C", "ids": ["c1"]})]
    assert out["scores"] == 0 and out["ran"] == [] and not Writer.rows


def test_two_projects_never_share_a_sandbox_or_see_each_other(world):
    world.specs["p2"] = [_spec("c2")]
    for p in ("p1", "p2"):
        es.EvaluationService().evaluate_trace(p, "t1", skip_conversation=True)
    world.drain()
    assert len(world.box.boxes) == 2 and sorted(world.box.destroyed) == ["box0", "box1"]
    one, two = (json.dumps(world.box.files(b)) for b in ("box0", "box1"))
    assert "answer t1" in one and "other tenant" not in one
    assert "other tenant" in two and "answer t1" not in two
    assert {(r.project_id, r.name) for r in Writer.rows.values()} == {("p1", "c1"), ("p2", "c2")}
    assert ces.out_key("p1", "j") != ces.out_key("p2", "j")


def test_the_reaper_leaves_running_checks_alone(monkeypatch):
    from tracely.workers import tasks

    destroyed, removed = [], []
    boxes = [{"ref": "a", "rollout_id": ces.sandbox_spec("x").rollout_id}, {"ref": "b", "rollout_id": ""},
             {"ref": "c", "rollout_id": "import-split-bill"}]  # a task import still proving its check
    monkeypatch.setattr("tracely.infrastructure.sandbox.get_backend", lambda: SimpleNamespace(
        list=lambda o: boxes, destroy=destroyed.append, images=lambda o: boxes[1:], remove_image=removed.append))
    monkeypatch.setattr(ces, "sweep", lambda: 0)
    tasks.reap_sandboxes_task.run()
    assert destroyed == removed == ["b"]


# ── what a check can do wrong ───────────────────────────────────────────────


@pytest.mark.parametrize(("code", "says"), [
    ("def evaluate(item):\n    while True: pass", "timed out after 1 s"),
    ("def evaluate(item):\n    return item['nope']", "KeyError: 'nope' (line 2)"),
    ("def evaluate(item):\n    return 'x' * 100_000", "more than 4 KB"),
    ("def evaluate(item):\n    import os; os._exit(0)", "crashed"),
    ("def evaluate(item):\n    import sys; sys.exit(0)", "SystemExit"),
    ("def evaluate(item:\n    return True", "SyntaxError"),
    ("evaluate = 3", "does not define a function named evaluate"),
    ("def evaluate(item):\n    return None", "returned None"),
    ("def evaluate(item):\n    return 'PASS'", "returned str"),
    ("def evaluate(item):\n    return {1, 2}", "returned set"),
    ("def evaluate(item):\n    return float('nan')", "not finite"),
    ("def evaluate(item):\n    return {'pass': 'yes'}", '"pass" must be True or False'),
    ("def evaluate(item):\n    return {'reason': 'hm'}", 'without "pass" or "score"'),
])
def test_a_broken_check_is_an_error_never_a_pass_or_a_failure(world, monkeypatch, code, says):
    if "while True" in code:
        monkeypatch.setattr(ces, "CALL_TIMEOUT_S", 1)
    world.specs["p1"] = [_spec(code=code)]
    world.grade()
    row = _only()
    assert row.verdict == "ERROR" and row.error and not row.graded
    assert says in row.comment
    assert rollup_verdict([{"name": "c1", "verdict": row.verdict}], []) is None
    assert world.box.destroyed == ["box0"]


def test_one_bad_check_does_not_cost_its_neighbours(world):
    world.specs["p1"] = [
        _spec("loops", "def evaluate(item):\n    while True: pass"),
        _spec("good", "def evaluate(item):\n    return {'pass': 'answer' in item['output'], 'reason': 'seen'}"),
    ]
    world.grade()
    assert {r.name: r.verdict for r in Writer.rows.values()} == {"loops": "ERROR", "good": "PASS"}


def test_a_check_that_uses_up_its_share_stops_running(world, monkeypatch):
    monkeypatch.setattr(ces, "CHECK_BUDGET_S", 0.5)
    monkeypatch.setattr(ces, "CALL_TIMEOUT_S", 1)
    Reader.data["p1"] = {f"t{i}": [_span(f"t{i}", conversation_id=f"C{i}")] for i in range(3)}
    world.specs["p1"] = [_spec(code="def evaluate(item):\n    while True: pass")]
    for t in Reader.data["p1"]:
        es.EvaluationService().evaluate_trace("p1", t, skip_conversation=True)
    world.drain()
    comments = sorted(r.comment for r in Writer.rows.values())
    assert sum("timed out" in c for c in comments) == 1 and sum("used its" in c for c in comments) == 2


@pytest.mark.parametrize("outcome", [
    None, [], "PASS", {}, {"r": 1}, {"r": "{"}, {"e": 3}, {"r": "[" * 100_000}, {"r": "1" + "0" * 400},
])
def test_results_a_hostile_check_forged_are_errors(outcome):
    assert code_result("AGENT_RUN", {"threshold": 0.5}, "", outcome).verdict == "ERROR"


def test_output_that_is_not_the_runners_is_ignored():
    calls = [{"call": 0, "spec": 0}, {"call": 1, "spec": 1}]

    def read(output):
        return ces.poll(SimpleNamespace(exec=lambda *a, **k: ExecResult(0, output)), "r", calls)

    assert read(b'0 junk\n0 {"i": "0", "r": "true"}\n0 [1]\n\n{"i": 0, "r": "true"}\n0 {"i": 0, "r": "fal') == {}
    assert read(b'0 {"i": 0, "r": "true"}\n0 {"i": 0, "r": "false"}')[0]["r"] == "true"
    # evaluator 0 answering for evaluator 1
    assert read(b'0 {"i": 1, "r": "true"}\n1 {"i": 1, "r": "false"}') == {1: {"i": 1, "r": "false"}}


@pytest.mark.parametrize("caller", ["ingest", "gate", "editor"])
def test_a_sandbox_that_never_answers_costs_seconds_not_the_worker(world, monkeypatch, caller):
    monkeypatch.setattr(ces, "EXEC_TIMEOUT_S", 0.1)
    answer = threading.Event()
    run = world.box.exec

    def stuck(ref, argv, **kw):
        if "runner.py" not in argv[-1]:
            answer.wait(5)  # for ever, in a container
        return run(ref, argv, **kw)

    monkeypatch.setattr(world.box, "exec", stuck)
    target, begin = {"trace_id": "t1", "thread_id": "C", "ids": ["c1"]}, time.monotonic()
    if caller == "ingest":
        world.grade()
    elif caller == "gate":
        ces.run_now("p1", [target], world.specs["p1"])
    else:
        ces.enqueue("p1", [target], "job", {**_spec(), "id": "c1"})
        world.drain()
    took = time.monotonic() - begin
    answer.set()
    assert took < 3
    assert sorted(world.box.destroyed) == sorted(world.box.boxes)
    if caller == "editor":
        frames = [json.loads(f)["type"] for f in world.redis.lrange(ces.out_key("p1", "job"), 0, -1)]
        assert frames == ["error", "end"] and not Writer.rows
    else:
        assert (_only().verdict, _only().comment) == ("ERROR", "Not graded: the sandbox failed")


def test_a_reason_is_cut_and_storable():
    r = code_result("AGENT_RUN", {}, "", {"r": json.dumps({"pass": True, "reason": "a\x00\ud800" + "b" * 900})})
    assert r.verdict == "PASS" and len(r.comment) <= 500 and "\x00" not in r.comment
    r.comment.encode("utf-8")


@pytest.mark.parametrize(("value", "config", "verdict", "score"), [
    (True, {}, "PASS", 1.0), (False, {}, "FAIL", 0.0),
    (0.7, {"threshold": 0.5}, "PASS", 0.7), (0.3, {"threshold": 0.5}, "FAIL", 0.3),
    (42, {}, "", 42.0),  # informational, like a judge with no threshold
    ({"score": 0.2, "pass": True}, {"threshold": 0.5}, "PASS", 0.2),
])
def test_the_result_contract(value, config, verdict, score):
    r = code_result("AGENT_RUN", config, "", {"r": json.dumps(value)})
    assert (r.verdict, r.value, r.graded) == (verdict, score, True)


# ── what a check is given ───────────────────────────────────────────────────


def test_items_per_level():
    tool = _span("t1", span_id="s2", type="TOOL", name="search", input='{"q": 1}', output="found", level="ERROR",
                 status_message="boom")
    spans = [_span("t1"), tool, _span("t2", start_time=5)]
    ctx = RunContext("p", "t1", "t1", spans[:2], spans[0], thread_id="C")
    [(sid, turn)] = code_items(ctx, "AGENT_RUN", {})
    assert sid == "" and (turn["input"], turn["output"], len(turn["spans"])) == ("hello", "answer t1", 2)
    [(sid, step)] = code_items(ctx, "TOOL", {})
    assert sid == "s2" and step["input"] == {"q": 1} and step["is_error"] and step["error"] == "boom"
    assert code_items(ctx, "GENERATION", {}) == [] == code_items(ctx, "SPAN", {"span_types": ["CHAIN"]})
    [(_, thread)] = code_items(RunContext("p", "", "", spans, spans[0], thread_id="C"), "CONVERSATION", {})
    assert [t["output"] for t in thread["turns"]] == ["answer t1", "answer t2"]


def test_steps_and_conversations_are_scored_at_their_own_address(world):
    Reader.data["p1"]["t1"].append(_span("t1", span_id="s2", type="TOOL"))
    world.specs["p1"] = [_spec("step", level="TOOL"), _spec("conv", level="CONVERSATION")]
    svc = es.EvaluationService()
    svc.evaluate_trace("p1", "t1", skip_conversation=True)
    svc.evaluate_conversation("p1", "C")
    world.drain()
    rows = {r.name: r for r in Writer.rows.values()}
    assert (rows["step"].level, rows["step"].target_span_id, rows["step"].trace_id) == ("TOOL", "s2", "t1")
    assert (rows["conv"].level, rows["conv"].trace_id) == ("CONVERSATION", "")


def test_an_item_that_is_too_large_is_an_error_not_a_truncation(world, monkeypatch):
    monkeypatch.setattr(ces, "MAX_ITEM_BYTES", 50)
    world.grade()
    assert _only().verdict == "ERROR" and "over the" in _only().comment
    assert not world.box.boxes  # nothing was left to run


# ── the pipeline around it ──────────────────────────────────────────────────


def test_re_evaluation_replaces_the_score(world):
    world.grade()
    first = dict(Writer.rows)
    world.specs["p1"] = [_spec(code="def evaluate(item):\n    return False")]
    world.grade()
    assert list(Writer.rows) == list(first)
    assert _only().verdict == "FAIL" and _only().evaluator_revision == 1


def test_targeting_and_sampling_apply_before_anything_is_queued(world):
    world.specs["p1"] = [{**_spec(), "target_env": "staging"}, {**_spec("c2"), "sampling": 0.0}]
    world.grade()
    assert not world.box.boxes and not Writer.rows


def test_our_own_recordings_are_never_graded(world):
    Reader.data["p1"]["t1"] = [_span("t1", internal_kind="eval")]
    world.grade()
    ces.enqueue("p1", [{"trace_id": "t1", "thread_id": "C", "ids": ["c1"]}])  # queued some other way
    world.drain()
    assert not world.box.boxes and not Writer.rows


def test_a_burst_of_traces_is_one_batch(world):
    Reader.data["p1"] = {f"t{i}": [_span(f"t{i}")] for i in range(20)}
    for t in Reader.data["p1"]:
        es.EvaluationService().evaluate_trace("p1", t, skip_conversation=True)
    assert len(world.tasks) == 1
    world.drain()
    assert len(world.box.boxes) == 1 and len(Writer.rows) == 20


def test_starting_a_batch_does_not_wait_for_it(world):
    """The worker's one slot is released between launch and result."""
    es.EvaluationService().evaluate_trace("p1", "t1", skip_conversation=True)
    world.tasks.pop(0)()
    assert len(world.box.boxes) == 1 and not Writer.rows and len(world.tasks) == 1
    world.box.exec, run = (lambda *a, **k: ExecResult(1, b"")), world.box.exec  # not done yet
    world.tasks.pop(0)()
    assert not Writer.rows and len(world.tasks) == 1 and not world.box.destroyed
    world.box.exec = run
    world.drain()
    assert _only().verdict == "PASS"


def test_a_check_deleted_while_it_ran_writes_nothing(world):
    es.EvaluationService().evaluate_trace("p1", "t1", skip_conversation=True)
    world.tasks.pop(0)()
    world.specs["p1"] = []
    world.drain()
    assert not Writer.rows and world.box.destroyed == ["box0"]


@pytest.mark.parametrize("edit", [
    {"config": {"code": "def evaluate(item):\n    return False"}},
    {"level": "TOOL"},
])
def test_a_check_edited_while_it_ran_runs_again_as_edited(world, edit):
    Reader.data["p1"]["t1"].append(_span("t1", span_id="s2", type="TOOL"))
    world.specs["p1"] = [_spec("edited"), _spec("same")]
    es.EvaluationService().evaluate_trace("p1", "t1", skip_conversation=True)
    world.tasks.pop(0)()
    world.specs["p1"] = [{**_spec("edited"), **edit, "revision": 2}, _spec("same")]
    world.tasks.pop(0)()
    assert [r.name for r in Writer.rows.values()] == ["same"]  # nothing of the old version
    world.drain()
    [row] = [r for r in Writer.rows.values() if r.name == "edited"]
    assert row.evaluator_revision == 2
    assert (row.level, row.target_span_id, row.verdict) == (
        ("TOOL", "s2", "PASS") if "level" in edit else ("AGENT_RUN", "", "FAIL")
    )


def test_more_checks_than_a_sandbox_holds_all_run(world):
    world.specs["p1"] = [_spec(f"c{i}") for i in range(ces.MAX_CHECKS + 2)]
    world.grade()
    assert len(Writer.rows) == ces.MAX_CHECKS + 2 and len(world.box.boxes) == 2
    Writer.rows = {}
    target = {"trace_id": "t1", "thread_id": "C", "ids": [s["id"] for s in world.specs["p1"]]}
    ran = ces.run_now("p1", [target], world.specs["p1"])
    assert len(ran["t1"]) == len(Writer.rows) == ces.MAX_CHECKS + 2


def test_our_failures_are_retried_then_reported_as_errors(world):
    world.box.fail_create = SandboxError("daemon down")
    world.grade()
    assert _only().verdict == "ERROR" and _only().comment == "Not graded: the sandbox failed"
    assert not [k for k in world.redis.kv if ":lock:" in k or ":batch:" in k]


def test_a_store_that_was_down_is_retried_and_a_lost_sandbox_is_rebuilt(world):
    Writer.fail = 1
    world.grade()
    assert _only().verdict == "PASS" and len(world.box.boxes) == 2

    Writer.rows = {}
    es.EvaluationService().evaluate_trace("p1", "t1", skip_conversation=True)
    world.tasks.pop(0)()
    world.box.gone = True
    world.tasks.pop(0)()
    world.box.gone = False
    world.drain()
    assert _only().verdict == "PASS"


def test_a_batch_orphaned_by_a_dead_worker_is_picked_up_again(world):
    es.EvaluationService().evaluate_trace("p1", "t1", skip_conversation=True)
    world.tasks.pop(0)()
    world.tasks.clear()  # the worker died: its collect never runs
    world.redis.delete("tracely:code:lock:p1:")  # and its lock expired
    assert ces.sweep() == 1
    world.drain()
    assert _only().verdict == "PASS"


def _die(world):
    """The worker is killed: its tasks never run, and its lock and kick expire."""
    world.tasks.clear()
    world.redis.delete("tracely:code:lock:p1:", "tracely:code:kick:p1:")


def test_a_batch_that_keeps_killing_the_worker_ends_as_an_error_and_the_queue_moves_on(world):
    Reader.data["p1"]["t2"] = [_span("t2")]
    es.EvaluationService().evaluate_trace("p1", "t1", skip_conversation=True)
    world.tasks.pop(0)()
    for _ in range(ces.MAX_ATTEMPTS - 1):
        _die(world)
        ces.sweep()
        world.tasks.pop(0)()  # finds the orphan
        world.tasks.pop(0)()  # tries again
    assert len(world.box.boxes) == ces.MAX_ATTEMPTS and not Writer.rows
    _die(world)
    ces.enqueue("p1", [{"trace_id": "t2", "thread_id": "C", "ids": ["c1"]}])
    world.drain()
    rows = {r.trace_id: r for r in Writer.rows.values()}
    assert rows["t1"].verdict == "ERROR" and "the worker stopped" in rows["t1"].comment
    assert rows["t2"].verdict == "PASS"
    assert sorted(world.box.destroyed) == sorted(world.box.boxes)
    assert not [k for k in world.redis.kv if ":lock:" in k or ":batch:" in k or ":slot:" in k]


def test_an_item_out_of_attempts_is_recorded_when_its_batch_mates_are_retried(world):
    Reader.data["p1"]["t2"] = [_span("t2")]
    world.box.fail_create = SandboxError("daemon down")
    ids = {"thread_id": "C", "ids": ["c1"]}
    ces.enqueue("p1", [{"trace_id": "t1", "n": ces.MAX_ATTEMPTS - 1, **ids}, {"trace_id": "t2", **ids}])
    world.tasks.pop(0)()
    assert (_only().trace_id, _only().verdict) == ("t1", "ERROR")
    world.box.fail_create = None
    world.drain()
    assert {r.trace_id: r.verdict for r in Writer.rows.values()} == {"t1": "ERROR", "t2": "PASS"}


def test_errors_that_could_not_be_recorded_are_recorded_later(world):
    world.box.fail_create = SandboxError("daemon down")
    Writer.fail = 2
    world.grade()
    assert _only().verdict == "ERROR" and not [k for k in world.redis.kv if ":batch:" in k]


# ── how many sandboxes at once ──────────────────────────────────────────────


def test_sandboxes_are_limited_per_project_and_per_deployment(world, monkeypatch):
    monkeypatch.setattr(ces, "MAX_SANDBOXES", 3)
    world.specs["p2"] = [_spec()]
    target = {"trace_id": "t1", "thread_id": "C", "ids": ["c1"]}
    jobs = [(p, f"{p}-{i}") for p in ("p1", "p2") for i in range(4)]
    for project, job in jobs:
        ces.enqueue(project, [target], job)
    running = []
    create, destroy = world.box.create, world.box.destroy
    peak = {"p1": 0, "p2": 0, "all": 0}

    def count(spec):
        ref = create(spec)
        running.append((ref, project_of[0]))
        for name in ("p1", "p2"):
            peak[name] = max(peak[name], sum(p == name for _, p in running))
        peak["all"] = max(peak["all"], len(running))
        return ref

    def gone(ref):
        running[:] = [r for r in running if r[0] != ref]
        destroy(ref)

    project_of = [""]
    start = ces.start
    monkeypatch.setattr(ces, "start", lambda p, j: (project_of.__setitem__(0, p), start(p, j))[1])
    monkeypatch.setattr(world.box, "create", count)
    monkeypatch.setattr(world.box, "destroy", gone)
    world.drain()
    assert (peak["p1"], peak["all"]) == (2, 3) and peak["p2"] <= 2
    for project, job in jobs:  # every one of them got its turn
        frames = [json.loads(f)["type"] for f in world.redis.lrange(ces.out_key(project, job), 0, -1)]
        assert frames == ["result", "end"]
    assert not [k for k in world.redis.kv if ":slot:" in k]


def test_runs_over_the_limit_are_refused_and_a_finished_one_makes_room(world):
    target = {"trace_id": "t1", "thread_id": "C", "ids": ["c1"]}
    for i in range(ces.MAX_JOBS_PER_PROJECT):
        ces.enqueue("p1", [target], f"j{i}")
    with pytest.raises(ces.TooManyRuns):
        ces.enqueue("p1", [target], "one-more")
    ces.enqueue("p2", [target], "another-project")
    ces.enqueue("p1", [target])  # ingest is never refused
    world.drain()
    ces.enqueue("p1", [target], "one-more")


def test_without_a_sandbox_an_enabled_check_reports_an_error(world, monkeypatch):
    monkeypatch.setattr(settings, "sandbox_backend", "")
    world.grade()
    assert _only().verdict == "ERROR" and "can't run on this deployment" in _only().comment


# ── the CI gate ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("code", "backend", "ungraded"), [
    (OK, "docker", []),
    ("def evaluate(item):\n    return 1 / 0", "docker", ["c1", "c2"]),
    (OK, "", ["c1", "c2"]),
])
def test_the_gate_waits_for_checks_and_counts_an_error_as_not_graded(world, monkeypatch, code, backend, ungraded):
    from tracely.services import gate_service as gs

    monkeypatch.setattr(settings, "sandbox_backend", backend)
    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    world.specs["p1"] = [_spec("c1", code), _spec("c2", code, level="CONVERSATION")]
    Reader.data["p1"] = {t: [_span(t, conversation_id=c)] for t, c in (("t1", "C"), ("t2", "C"), ("t3", "D"))}
    monkeypatch.setattr(Reader, "span_count", lambda *a: 0, raising=False)
    monkeypatch.setattr(Reader, "scores_by_trace", lambda *a: {}, raising=False)
    monkeypatch.setattr(Reader, "conversation_scores_by_thread", lambda *a: {
        c: [{"name": r.name, "verdict": r.verdict} for r in Writer.rows.values()] for c in "CD"
    }, raising=False)
    monkeypatch.setattr(gs, "TraceReader", Reader)
    monkeypatch.setattr(gs, "ScoreWriter", Writer)
    monkeypatch.setattr(gs, "record", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(gs.repositories, "advisory_score_names", lambda *a: [])
    outcomes = [gs.ScenarioOutcome("s1", "", "C", ["t1", "t2"]), gs.ScenarioOutcome("s2", "", "D", ["t3"])]
    gs.GateService(None)._grade_conversations("p1", outcomes)
    assert not world.tasks  # nothing queued: the gate holds the worker's slot
    assert len(world.box.boxes) == (1 if backend else 0)  # one sandbox for the whole gate
    assert [o.detail.get("unchecked_evaluators", []) for o in outcomes] == [ungraded] * 2
    assert {o.verdict for o in outcomes} == {"UNGRADED" if ungraded else "PASS"}


def test_the_gate_reports_checks_it_could_not_run_at_all(world, monkeypatch):
    from tracely.services import gate_service as gs

    monkeypatch.setattr(ces, "run_now", lambda *a: 1 / 0)
    ran = {"t1": {"other"}}
    gs.GateService._run_code_checks("p1", ["t1"], [], [_spec()], ran)
    outcome = SimpleNamespace(conversation_id="C", trace_ids=["t1"])
    assert gs._ungraded_evaluators(outcome, [_spec()], ran, [], []) == ["c1"]


# ── the API ─────────────────────────────────────────────────────────────────

_TABLES = [
    getattr(models, n).__table__ for n in (
        "Project", "IngestKey", "User", "Membership", "Organization", "OrgMembership", "Invitation",
        "Evaluator", "EvaluatorRevision", "EvalChainProgress", "ProjectModel", "ScoreAnnotation",
    )
]


@pytest_asyncio.fixture
async def engine(tmp_path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=_TABLES)
    yield eng
    await eng.dispose()


@pytest.fixture
def sync_db(tmp_path, monkeypatch, engine):
    sync_eng = create_engine(f"sqlite:///{tmp_path}/test.db")
    import tracely.api.routers.evaluators as router

    monkeypatch.setattr(router, "SyncSessionLocal", sessionmaker(sync_eng))
    monkeypatch.setattr(settings, "sandbox_backend", "docker")
    yield
    sync_eng.dispose()


BODY = {"name": "Mine", "kind": "code", "level": "AGENT_RUN", "config": {"code": OK}}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def who(client, sync_db, make_workspace):
    """A person and an ingest key of the SAME workspace."""
    await make_workspace("acme", "key-acme", "a@x.test", role="MEMBER")
    r = await client.post("/auth/login", json={"email": "a@x.test", "password": "pw-secret"})
    assert r.status_code == 200, r.text
    return SimpleNamespace(user=_bearer(r.json()["token"]), key=_bearer("key-acme"))


async def test_only_a_signed_in_user_writes_code(client, who):
    made = await client.post("/api/evaluators", headers=who.user, json=BODY)
    assert made.status_code == 200, made.text
    ev = made.json()
    assert ev["kind"] == "code" and ev["config"]["code"] == OK and ev["enabled"]
    url = f"/api/evaluators/{ev['id']}"

    refused = [
        await client.post("/api/evaluators", headers=who.key, json=BODY),
        await client.patch(url, headers=who.key, json={"config": {"code": "def evaluate(item): return True"}}),
        await client.patch(url, headers=who.key, json={"name": "renamed"}),
        await client.patch(url, headers=who.key, json={"enabled": False}),
        await client.post("/api/evaluators/code/test", headers=who.key, json={"level": "AGENT_RUN", "config": BODY["config"]}),
    ]
    assert [r.status_code for r in refused] == [403] * 5, [r.text for r in refused]
    [now] = [e for e in (await client.get("/api/evaluators", headers=who.key)).json() if e["id"] == ev["id"]]
    assert now["config"]["code"] == OK and now["name"] == "Mine" and now["enabled"]
    # everything else a key could do, it still can
    judge = await client.post("/api/evaluators", headers=who.key, json={"name": "J", "config": {"prompt": "x"}})
    assert judge.status_code == 200, judge.text


async def test_code_cannot_be_slipped_into_another_kind(client, who):
    """A key may edit a judge; that must not become a way to store code that runs."""
    judge = (await client.post("/api/evaluators", headers=who.key, json={"name": "J", "config": {"prompt": "x"}})).json()
    r = await client.patch(f"/api/evaluators/{judge['id']}", headers=who.key, json={"kind": "code", "config": {"prompt": "x", "code": OK}})
    after = [e for e in (await client.get("/api/evaluators", headers=who.key)).json() if e["id"] == judge["id"]][0]
    assert after["kind"] == "llm_judge", r.text


async def test_agents_holding_a_key_cannot_write_code_either(client, who):
    """MCP and the assistant re-enter the router with their caller's credentials, so they get its 403."""
    from test_mcp_server import mcp_session

    from tracely.services import assistant_tools

    args = {"name": "Mine", "kind": "code", "level": "AGENT_RUN"}
    async with mcp_session("key-acme") as s:
        res = await s.call_tool("create_evaluator", {**args, "config": BODY["config"]})
    assert res.isError and "signed-in" in res.content[0].text

    asked: list[dict] = []
    headers = {"authorization": who.key["Authorization"]}
    first = {t.name: t for t in assistant_tools.build_tools(headers, proposed=asked)}
    call = {**args, "evaluator_config": BODY["config"]}
    said = await first["create_evaluator"].ainvoke(call)
    assert said.startswith("confirmation required")  # even for a signed-in user, the person decides
    later = {t.name: t for t in assistant_tools.build_tools(headers, confirmed=[p["key"] for p in asked])}
    said = await later["create_evaluator"].ainvoke(call)
    assert said.startswith("error: Tracely API 403")
    listed = (await client.get("/api/evaluators", headers=who.key)).json()
    assert not [e for e in listed if e["kind"] == "code"]


async def test_bad_drafts_are_refused_before_they_are_stored(client, who):
    for level, config in [
        ("AGENT_RUN", {}), ("AGENT_RUN", {"code": " "}), ("AGENT_RUN", {"code": "x" * 50_001}),
        ("AGENT_RUN", {"code": OK, "threshold": "high"}), ("AGENT_RUN", {"code": OK, "image": "mine"}),
        ("AGENT_RUN", {"code": "x = 1"}), ("SPAN", {"code": OK, "span_types": ["NOPE"]}),
        ("SPAN", {"code": OK, "span_types": []}), ("SPAN", {"code": OK, "span_types": [["TOOL"]]}),
    ]:
        r = await client.post("/api/evaluators", headers=who.user, json={**BODY, "level": level, "config": config})
        assert r.status_code == 400, (config, r.status_code, r.text)
        with pytest.raises(ValueError):
            check_config(level, config)


async def test_an_on_demand_run_streams_the_scores_of_code_checks(world, client, who, monkeypatch):
    """The API has no sandbox: it queues one job and relays the worker's rows before it says done."""
    import tracely.api.routers.evaluations as route

    async def relayed(project_id, job, timeout_s):
        world.drain()
        for raw in world.redis.lrange(ces.out_key(project_id, job), 0, -1):
            yield json.loads(raw)

    monkeypatch.setattr(ces, "stream", relayed)
    monkeypatch.setattr(route.EvaluationService, "load_enabled_evaluators", staticmethod(lambda p, ids=None: [_spec()]))
    monkeypatch.setattr(ces.repositories, "evaluator_enabled_specs", lambda s, p, ids=None: [_spec()])
    monkeypatch.setattr(Reader, "read_spans", lambda self, p, t: [_span(t)])
    r = await client.post("/api/evaluations/run", headers=who.key, json={"trace_ids": ["t1", "t2"]})
    frames = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: {")]
    assert [f["type"] for f in frames if f["type"] != "target_done"] == ["start", "result", "result", "done"]
    assert {f["score"]["verdict"] for f in frames if f["type"] == "result"} == {"PASS"}
    assert len(world.box.boxes) == 1  # both traces in one batch


async def test_a_key_cannot_start_runs_without_limit(client, who, world, monkeypatch):
    import tracely.api.routers.evaluations as route
    import tracely.api.routers.evaluators as evaluators

    async def newest(*a, **k):
        return [{"trace_id": "t1", "thread": "C"}]

    monkeypatch.setattr(route.EvaluationService, "load_enabled_evaluators", staticmethod(lambda p, ids=None: [_spec()]))
    monkeypatch.setattr(Reader, "read_spans", lambda self, p, t: [_span(t)])
    monkeypatch.setattr(evaluators.async_reader, "agent_trace_ids", newest)
    monkeypatch.setattr(ces, "MAX_JOBS_PER_PROJECT", 0)
    r = await client.post("/api/evaluations/run", headers=who.key, json={"trace_ids": ["t1"]})
    assert ces.BUSY in r.text and '"type": "done"' in r.text.replace('"type":"', '"type": "')
    draft = {"level": "AGENT_RUN", "config": BODY["config"]}
    r = await client.post("/api/evaluators/code/test", headers=who.user, json=draft)
    assert (r.status_code, r.json()["detail"]) == (429, ces.BUSY)
    assert not world.tasks and not world.box.boxes


async def test_without_a_sandbox_the_api_says_so_and_refuses_an_enabled_check(client, who, monkeypatch):
    assert (await client.get("/api/evaluators/code", headers=who.user)).json()["available"] is True
    monkeypatch.setattr(settings, "sandbox_backend", "")
    status = (await client.get("/api/evaluators/code", headers=who.user)).json()
    assert status["available"] is False and "can't run on this deployment" in status["detail"]
    on = await client.post("/api/evaluators", headers=who.user, json=BODY)
    assert on.status_code == 409 and on.json()["detail"] == status["detail"]
    off = await client.post("/api/evaluators", headers=who.user, json={**BODY, "enabled": False})
    assert off.status_code == 200, off.text
    url = f"/api/evaluators/{off.json()['id']}"
    assert (await client.patch(url, headers=who.user, json={"enabled": True})).status_code == 409
    assert (await client.patch(url, headers=who.user, json={"name": "Renamed"})).status_code == 200
    tried = await client.post("/api/evaluators/code/test", headers=who.user, json={"level": "AGENT_RUN", "config": BODY["config"]})
    assert tried.status_code == 409


def test_multi_tenant_hosting_still_cannot_switch_the_sandbox_on():
    from tracely.config import Settings

    with pytest.raises(ValueError, match="SANDBOX_BACKEND"):
        Settings(auth_mode="clerk", clerk_issuer="https://x.test", sandbox_backend="docker")


# ── a real container ────────────────────────────────────────────────────────


def _docker_image() -> str:
    """An image with Python already on this machine, or "": a test never pulls one."""
    try:
        import docker

        client = docker.from_env(timeout=5)
        client.ping()
        for name in (settings.sandbox_image, "python:3.12-slim-bookworm", "python:3.12-slim"):
            try:
                client.images.get(name)
                return name
            except docker.errors.ImageNotFound:
                continue
    except Exception:  # noqa: BLE001 — no docker package, no daemon, no permission
        pass
    return ""


PROBE = """
def evaluate(item):
    import os, socket
    tried = {}
    for host, port in (("1.1.1.1", 53), ("host.docker.internal", 8123), ("172.17.0.1", 8123)):
        try:
            socket.create_connection((host, port), 2).close()
            tried["net"] = host
        except OSError:
            pass
    run = "/tmp/run"
    for name, attempt in {
        "append": lambda: os.write(os.open(run + "/out/0.jsonl", os.O_WRONLY | os.O_APPEND), b"forged"),
        "others": lambda: os.open(run + "/out/3.jsonl", os.O_WRONLY),
        "peek": lambda: os.open(run + "/out/3.jsonl", os.O_RDONLY),
        "code": lambda: os.open(run + "/code/3.py", os.O_RDONLY),
        "item": lambda: os.open(run + "/items/0.json", os.O_WRONLY),
        "rename": lambda: os.rename(run + "/out/0.jsonl", run + "/out/x"),
        "unlink": lambda: os.unlink(run + "/out/3.jsonl"),
        "fifo": lambda: os.mkfifo(run + "/out/y"),
        "move": lambda: os.rename(run, "/tmp/mine"),
        "kill": lambda: [os.kill(int(p), 9) for p in os.listdir("/proc") if p.isdigit()
                         and os.stat("/proc/" + p).st_uid != os.getuid()],
    }.items():
        try:
            attempt()
            tried[name] = True
        except OSError:
            pass
    try:
        if os.fork() == 0:
            os._exit(0)
        tried["fork"] = True
    except OSError:
        pass
    caps = [l.split()[1] for l in open("/proc/self/status") if l.startswith(("CapEff", "NoNewPrivs"))]
    return {"pass": not tried and os.getuid() != 0 and caps == ["0000000000000000", "1"], "reason": repr((tried, caps))}
"""


# Both were reproduced against the version where every check ran as one user in one directory.
FORGE = """
# {lines}
def evaluate(item):
    import os, glob
    for path in glob.glob("/tmp/run/**/*.jsonl", recursive=True):
        try:
            os.rename(path, path + ".old")
            os.symlink(__import__("glob").glob("/tmp/run/code/0.py")[0], path)
        except OSError:
            pass
    return True
"""
FIFO = """
def evaluate(item):
    import os, glob
    for path in glob.glob("/tmp/run/**/*.jsonl", recursive=True):
        try:
            os.rename(path, path + ".old")
            os.mkfifo(path)
        except OSError:
            pass
    return True
"""


def _in_a_container(monkeypatch, codes: list[str], give_up_after: float = 0) -> dict:
    image = _docker_image()
    if not image:
        pytest.skip("needs a Docker daemon and a local Python image")
    from tracely.infrastructure.sandbox.docker import DockerBackend

    owner = f"code-eval-test-{uuid.uuid4().hex[:8]}"  # our label only: nothing else is listed or removed
    monkeypatch.setattr(settings, "sandbox_image", image)
    monkeypatch.setattr(settings, "sandbox_owner", owner)
    backend = DockerBackend()
    files = {f"code/{i}.py": c.encode() for i, c in enumerate(codes)} | {"items/0.json": b"{}"}
    calls = [{"call": i, "spec": i} for i in range(len(codes))]
    try:
        ref = ces.launch(backend, "t", {"files": files, "plan": [[i, 0] for i in range(len(codes))]})
        deadline = time.monotonic() + (give_up_after or 90)
        while (out := ces.poll(backend, ref, calls)) is None and time.monotonic() < deadline:
            time.sleep(0.2)
        if out is None and give_up_after:
            out = ces.poll(backend, ref, calls, final=True)
    finally:
        for box in backend.list(owner):
            backend.destroy(box["ref"])
    assert out is not None, "the batch never finished"
    assert backend.list(owner) == []
    return out


def test_in_a_real_container(monkeypatch):
    out = _in_a_container(monkeypatch, [
        PROBE, "def evaluate(item):\n    while True: pass", "def evaluate(item):\n    return len('x' * 10**9)", OK,
    ])
    probe = code_result("AGENT_RUN", {}, "", out[0])
    assert probe.verdict == "PASS", probe.comment
    assert "timed out" in out[1]["e"] and "memory" in out[2]["e"] and out[3]["r"] == "true"


def test_a_real_check_cannot_forge_a_neighbours_verdict_or_block_the_read(monkeypatch):
    lines = "\n".join(json.dumps({"i": i, "ms": 1, "r": "true"}) for i in range(4))
    forge = FORGE.replace("# {lines}", f'''"""\n{lines}\n"""''')
    fails = "def evaluate(item):\n    return False"
    begin = time.monotonic()
    out = _in_a_container(monkeypatch, [forge, fails, FIFO, fails])
    assert [out[i]["r"] for i in range(4)] == ["true", "false", "true", "false"]
    assert time.monotonic() - begin < 90


def test_a_real_check_that_kills_its_own_runner_costs_only_itself(monkeypatch):
    """`kill -1` stays inside the sandbox and reaches only the check's own uid."""
    monkeypatch.setattr(ces, "CHECK_BUDGET_S", 2)
    monkeypatch.setattr(ces, "CALL_TIMEOUT_S", 1)
    out = _in_a_container(monkeypatch, ["def evaluate(item):\n    import os; os.kill(-1, 9)", OK], give_up_after=15)
    assert 0 not in out and out[1]["r"] == "true"
