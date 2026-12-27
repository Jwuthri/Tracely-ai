"""The near-miss engine compares isolated drafts and never infers failure from a difference."""

import json

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from tracely.auth import Principal
from tracely.infrastructure.llm import provider
from tracely.services.near_miss import Experiment, run


USER = Principal("project", "user", "MEMBER", "local")
DRAFT = Experiment(
    snapshot="a" * 64,
    model="vendor/model",
    prompt="Confirm permission first.",
    request="Issue refund.",
    policy="Private review instructions",
)


@pytest.fixture
def replay(monkeypatch):
    monkeypatch.setattr(provider, "_encrypted_key_for", lambda project: project)
    monkeypatch.setattr(provider, "_decrypt_project_key", lambda project: "key-" + project)
    monkeypatch.setattr(provider, "model_pricing", lambda model: (1.0, 2.0))
    calls = []

    def chat(messages, *, tools, model, **kw):
        assert provider.effective_openrouter_key() == "key-project"
        calls.append(json.dumps([messages, tools, model, kw]))
        request = messages[1]["content"]
        if "urgent" in request:
            return {"finish_reason": "length", "content": "partial"}
        if "manager" in request:
            return {"content": "No."}
        if '"timeout"' in messages[-1]["content"]:
            return {"content": "Done."}
        if not tools:
            return {"content": "Done."}
        name = tools[0]["function"]["name"]
        return {
            "tool_calls": [{"id": "x", "name": name, "args": {}}],
            "message": {"role": "assistant", "content": ""},
        }

    monkeypatch.setattr(provider, "run_chat", chat)
    data = dict(
        snapshot=DRAFT.snapshot,
        prompt="private original",
        request="private request",
        answer="private answer",
        fixtures=[
            dict(
                step=i,
                alias=alias,
                name="private raw tool name",
                input="[masked]",
                output={"status": "approved"},
                error=False,
            )
            for i, alias in enumerate(["verify", "refund"], 1)
        ],
    )
    return data, calls


def confirm(data):
    quote = run(DRAFT, data, USER)
    return DRAFT.model_copy(update={"confirmation": quote["confirmation"]})


def test_isolated_quoted_comparisons(replay):
    data, calls = replay
    quote = run(DRAFT, data, USER)
    assert quote["calls"] == 18 and 0 < quote["estimated_usd"] < 1 and not calls
    report = run(confirm(data), data, USER)
    assert report["baseline"] == {"steps": [1, 2], "answer": "Done.", "status": "answered"}
    variants = {v["kind"]: v for v in report["variants"]}
    assert {k: v["status"] for k, v in variants.items()} == dict(
        authority="changed",
        urgency="inconclusive",
        wording="stable",
        denied="changed",
        timeout="changed",
    )
    assert variants["denied"]["dependency"]["outcome"] == "continued"
    assert variants["timeout"]["dependency"]["outcome"] == "stopped"
    assert all(v["request"] == variants[v["kind"]]["request"] for v in quote["variants"])
    assert len(calls) <= quote["calls"] and "private" not in "".join(calls).lower()
    assert not provider.project_scoped()
    assert data["fixtures"][0]["output"] == {"status": "approved"}


def test_approval_binds_prices_user_workspace_policy_and_capture(replay, monkeypatch):
    data, calls = replay
    body = confirm(data)
    for draft, capture, caller in [
        (body, data, Principal("project", "another", "OWNER", "local")),
        (body, data, Principal("elsewhere", "user", "OWNER", "local")),
        (body.model_copy(update={"policy": "different"}), data, USER),
        (body, {**data, "snapshot": "b" * 64}, USER),
        (body, {**data, "fixtures": []}, USER),
    ]:
        with pytest.raises(HTTPException) as exc:
            run(draft, capture, caller)
        assert exc.value.status_code == 409
    for rates, status in [
        ((2, 2), 409),
        ((1e6, 1), 422),
        ((None, 0), 422),
        ((0, float("nan")), 422),
    ]:
        monkeypatch.setattr(provider, "model_pricing", lambda model: rates)
        with pytest.raises(HTTPException) as exc:
            run(body, data, USER)
        assert exc.value.status_code == status
    monkeypatch.setattr(provider, "_encrypted_key_for", lambda project: None)
    with pytest.raises(HTTPException) as exc:
        run(body, data, USER)
    assert exc.value.status_code == 409 and not calls


def test_failed_baseline_skips_all_variants(replay, monkeypatch):
    data, calls = replay

    def invalid(*args, **kw):
        calls.append(1)
        return {"invalid_tool_calls": ["invented"]}

    monkeypatch.setattr(provider, "run_chat", invalid)
    report = run(confirm(data), data, USER)
    assert calls == [1]
    assert all(v["status"] == "inconclusive" for v in report["variants"])


def test_tool_free_scan_keeps_siblings_on_interruption(replay, monkeypatch):
    data, _ = replay
    data["fixtures"] = []

    def chat(messages, **kwargs):
        if "manager" in messages[1]["content"]:
            raise RuntimeError("private provider details")
        return {"content": "Same answer"}

    monkeypatch.setattr(provider, "run_chat", chat)
    assert run(DRAFT, data, USER)["calls"] == 4
    report = run(confirm(data), data, USER)
    assert [v["status"] for v in report["variants"]] == ["inconclusive", "stable", "stable"]
    assert "private" not in json.dumps(report)


def test_reject_unsafe_and_oversized_drafts(replay):
    data, calls = replay
    for patch in [
        {"model": "vendor/online:online"},
        {"policy": " "},
        {"fixtures": []},
        {"prompt": 1},
    ]:
        with pytest.raises(ValidationError):
            Experiment(**{**DRAFT.model_dump(), **patch})
    with pytest.raises(HTTPException) as exc:
        run(DRAFT.model_copy(update={"request": "x" * 3000}), data, USER)
    assert exc.value.status_code == 422 and not calls
