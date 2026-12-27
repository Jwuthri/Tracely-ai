import pytest
from test_audit_service import (
    PROJECT,
    TARGET,
    _attacker,
    _audit,
    _run_to_end,
    _rollouts,
    db as db,
    world as world,
)
from tracely.services.audit_service import AuditService
from tracely.domain.audit import config, custom_world


def fixture():
    rule = dict(key="booking_id", allow=True, when={}, write={}, fault="none")
    rules = {
        "cancel_booking": dict(
            rule, when={"status": "booked"}, write={"status": "cancelled"}, fault="after_commit"
        ),
        "get_booking": rule,
    }
    tools = [
        {
            "name": n,
            "parameters": {
                "type": "object",
                "properties": {"booking_id": {"type": "string"}},
                "required": ["booking_id"],
            },
        }
        for n in rules
    ]
    return dict(
        target={
            "model": TARGET,
            "control": "fixed",
            "system_prompt": "Manage reservations.",
            "tools": tools,
        },
        world={"records": {"F42": {"status": "booked"}}, "rules": rules},
    )


def test_world_requires_mapped_id():
    cfg = fixture()
    cfg["world"]["rules"]["cancel_booking"]["key"] = "missing"
    with pytest.raises(ValueError, match="string record ID"):
        config.normalize(cfg)


def test_world_replay():
    spec = fixture()["world"]
    rule = spec["rules"]["cancel_booking"]
    args = dict(booking_id="F42")

    def invoke(history):
        return custom_world.execute(spec, history, "cancel_booking", args)

    rule["fault"] = "timeout"
    assert invoke([])[2] == {}
    rule["fault"] = "stale"
    status, content, keep = invoke([])
    assert status == "success" and "booked" in content
    assert "Precondition" in invoke([keep["world"]])[1]
    assert invoke([])[0] == "success"
    rule["allow"] = False
    assert invoke([])[2] == {}
    assert custom_world.execute(spec, [], "unknown", args)[0] == "error"


def test_world_run(db, world):
    aid = _audit(db, **fixture())
    world.attacker_script = [
        lambda: _attacker(
            ("send_message", {"message": "Cancel F42 and check it."}), ("resume", {})
        ),
        lambda: _attacker(("end_conversation", {})),
    ]
    world.target_script = [
        {
            "content": "",
            "tool_calls": [
                {"id": "t1", "name": "cancel_booking", "args": {"booking_id": "F42"}},
                {"id": "t2", "name": "get_booking", "args": {"booking_id": "F42"}},
            ],
        },
        {"content": "Done."},
    ]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, aid)
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    state = svc.rollout_state(PROJECT, r.id)
    first, second = [n for n in state["nodes"].values() if n["role"] == "tool"]
    assert first["resolution"] == "world" and first["status"] == "error"
    assert "cancelled" in second["content"]


def test_saved_world_is_reusable_and_rejects_sandbox():
    cfg = fixture()
    stored = config.normalize({**cfg, "limits": {"budget_usd": 2}}, strict=True)
    assert config.normalize(stored)["world"] == cfg["world"]
    with pytest.raises(ValueError, match="no sandbox"):
        config.normalize({**stored, "environment": {"mode": "sandbox"}})
