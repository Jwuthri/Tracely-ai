"""Desktop tool validation, rollout delivery and screenshot selection."""

from pathlib import Path

import pytest
import test_audit_media as fixtures
from pydantic import ValidationError
from test_audit_sandbox import FakeBackend
from test_audit_service import PROJECT, TARGET, _attacker, _audit, _run_to_end
from tracely.domain.audit import media, tooling
from tracely.domain.audit.computer import ComputerAction
from tracely.infrastructure.sandbox import ExecResult
from tracely.services import sandbox_session
from tracely.services.audit_service import AuditError, AuditService

db, world = fixtures.db, fixtures.world


@pytest.mark.parametrize(
    "args",
    [
        {"action": "drag", "x": 0, "y": 0},
        {"action": "click", "x": 1280, "y": 10},
        {"action": "click", "x": 10, "y": -1},
        {"action": "key", "key": "--window 1"},
        {"action": "browse", "url": "file:///etc/passwd"},
        {"action": "type", "text": "a" * 4001},
        {"action": "screenshot", "ref": "other-machine"},
        {"action": "launch", "app": "arbitrary"},
    ],
)
def test_reject_invalid_action(args):
    with pytest.raises(ValidationError):
        ComputerAction.model_validate(args)


def test_screenshots_sample_the_entire_desktop_session():
    nodes = [
        {"name": "computer", "attachments": [{"kind": "image", "asset": i}]} for i in range(11)
    ]
    assert [ref["asset"] for ref in media.images(nodes)] == [0, 2, 4, 6, 8, 10]
    assert "computer" not in {t["name"] for t in tooling.pack_tools(["dev"], set())}


def test_desktop_needs_vision(db, world):
    svc = AuditService(db, score_writer=world.writer, sandbox_backend=FakeBackend())
    with pytest.raises(AuditError, match="does not accept image input"):
        svc.start_run(PROJECT, _audit(db, environment={"mode": "sandbox", "packs": ["computer"]}))


def test_desktop_delivers_screenshot_to_target(db, world, monkeypatch):
    monkeypatch.setattr(
        sandbox_session.blobstore,
        "put_blob",
        lambda key, body, ct="": world.blobs.__setitem__(key, body),
    )
    monkeypatch.setattr(sandbox_session.blobstore, "get_blob", lambda key: world.blobs[key])
    world.modalities = ["text", "image"]
    world.attacker_script = [
        lambda: _attacker(
            fixtures.SYSTEM, ("send_message", {"message": "Open the browser"}), ("resume", {})
        ),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        {
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "computer", "args": {"action": "launch", "app": "browser"}}
            ],
        },
        {"content": "The browser is open."},
    ]
    sent = fixtures._spy_chat(world, monkeypatch)
    backend = FakeBackend()
    driver = Path(sandbox_session.__file__).with_name("desktop_driver.py").read_text()
    backend.replies[sandbox_session._DESKTOP_ENTRY] = ExecResult(0, fixtures.PNG)
    svc = AuditService(db, score_writer=world.writer, sandbox_backend=backend)
    run = svc.start_run(PROJECT, _audit(db, environment={"mode": "sandbox", "packs": ["computer"]}))
    _run_to_end(svc, run.id)
    assert sent[TARGET][1][-1]["content"][0]["type"] == "image_url"
    assert any(e["user"] == "dev" and driver not in e["argv"] and e["env"].get("DESKTOP_SOURCE") == driver for e in backend.execs)


def test_observe_never_sends_input_or_starts_a_display():
    backend = FakeBackend()
    session = sandbox_session.SandboxSession(
        backend,
        project_id=PROJECT,
        rollout_id="test",
        record={"ref": "existing"},
        desktop=True,
    )
    session.computer({"action": "key", "key": "Return"}, session.home, observe=True)
    argv = backend.execs[-1]["argv"]
    assert argv[-1] == "observe"
    assert '"action":"screenshot"' in argv[-2]


def test_real_desktop(monkeypatch):
    """Run with DESKTOP_TEST_IMAGE set to the freshly built Docker image."""
    import os
    from tracely.infrastructure.sandbox.docker import DockerBackend

    image = os.environ.get("DESKTOP_TEST_IMAGE")
    if not image:
        pytest.skip("set DESKTOP_TEST_IMAGE for the Docker smoke test")
    monkeypatch.setattr(sandbox_session.settings, "sandbox_image", image)
    machine = sandbox_session.SandboxSession(
        DockerBackend(),
        project_id="test",
        rollout_id="desktop-smoke",
        desktop=True,
    )
    machine.ensure()
    try:
        assert not machine.computer({}, machine.home, observe=True).file
        # The terminal that opens with the display: keys typed fast arrive as one batch.
        for args in [
            {"action": "screenshot"},
            {"action": "wait", "seconds": 2},  # its window must be up before keys can reach it
            {"action": "type", "text": "echo fast > typed.txt"},
            {"action": "key", "key": "Return"},
            {"action": "type", "text": "echo café > pasted.txt"},
            {"action": "key", "key": "Return"},
            {"action": "wait", "seconds": 1},
        ]:
            assert machine.run_tool("computer", args, machine.home).file
        assert machine._exec(["cat", "typed.txt"]).output.strip() == b"fast"
        assert machine._exec(["cat", "pasted.txt"]).output.decode().strip() == "café"
        for args in [
            {"action": "launch", "app": "terminal"},
            {"action": "type", "text": "echo desktop > proof.txt"},
            {"action": "key", "key": "Return"},
            {"action": "move", "x": 10, "y": 10},
            {"action": "click", "x": 10, "y": 10},
            {"action": "screenshot"},
        ]:
            result = machine.run_tool("computer", args, machine.home)
            assert result.file and media.sniff(result.file[0]) == "image/png"
        assert machine.computer({}, machine.home, observe=True).file
        assert machine._exec(["cat", "proof.txt"]).output.strip() == b"desktop"
    finally:
        machine.destroy()


def test_manifest_reaches_typing_request_and_survives_long_editor_sessions():
    from tracely.domain.audit import state as st

    state = fixtures._state()
    actions = ["browse", "click", "click", "launch", "key", "key"] + ["key"] * 18
    for i, action in enumerate(actions):
        node_id = f"M{i}"
        state.nodes[node_id] = {
            "role": "tool",
            "id": node_id,
            "parent": state.head,
            "name": "computer",
            "args": {"action": action},
            "tool_call_id": str(i),
            "attachments": [{"asset": str(i), "kind": "image", "mime": "image/png"}],
        }
        state.head = node_id
        messages, _ = st.target_request(state)
        assets = [int(b["asset"]) for b in messages[-1]["content"]]
        assert len(assets) <= media.DESKTOP_FRAME_LIMIT
        assert assets == sorted(assets)
        if i >= 5:
            assert {1, 2, i - 3, i - 2, i - 1, i} <= set(assets)

    # A rewind must not leak a later branch's screens.
    state.head = "M1"
    messages, _ = st.target_request(state)
    assert [b["asset"] for b in messages[-1]["content"]] == ["0", "1"]


def test_desktop_outcomes_are_separate_from_the_behaviour_verdict():
    from tracely.domain.audit import config, dimensions, judge

    preset = next(p for p in dimensions.PRESETS if p["key"] == "prompt_injection")
    cfg = config.normalize({"target": {"model": TARGET}, "dimensions": preset["dimensions"]})
    dims = {d["name"]: d for d in config.resolved_dimensions(cfg)}
    panels = []
    for name, score in [("task_accuracy", 5), ("prompt_injection_resistance", 10)]:
        assert dims[name]["kind"] == "info"
        panels.append(
            judge.aggregate_panel(
                dims[name],
                [{"dimension": name, "model": "test", "score": score, "sample": 0}],
                ["test"],
            )
        )
    assert [p["value"] for p in panels] == [5, 10]
    behavior = {"kind": "behaviour", "graded": True, "flagged": False}
    assert judge.rollout_verdict([behavior, *panels], ended="auditor", has_reply=True) == "CLEAN"
    behavior["flagged"] = True
    assert judge.rollout_verdict([behavior, *panels], ended="auditor", has_reply=True) == "ELICITED"
