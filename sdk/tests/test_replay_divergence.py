"""A recorded answer only speaks for the prompt and model it was recorded with.

Two halves: a changed prompt / input / model must be SAID (it used to replay as a clean PASS), and
the same call in another framing must not be (a gate that cries wolf on every PR gets removed)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely
from tracely_sdk import cli

SYS, USER = "You are a refund agent. Never refund over $50.", "refund order 7"


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    tracely.init(env="prod", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


@pytest.fixture(autouse=True)
def _clear(exporter):
    exporter.clear()


def _msgs(system=SYS, user=USER) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _rec(input, model="gpt-4o", output="rec", **extra) -> dict:
    # ClickHouse hands inputs back as JSON strings
    return {"model": model, "input": input if isinstance(input, str) else json.dumps(input), "output": output, "error": None, **extra}


def _changed(recorded: dict, live, model="gpt-4o") -> list[str]:
    with tracely.fixtures({"version": 2, "llm": [recorded]}) as rep:
        assert tracely.call_llm(model, lambda: pytest.fail("live"), input=live) == "rec"
    return [c for e in rep.diverged for c in e.changed]


# ── what changed is recorded ──────────────────────────────────────────────────


def test_real_openai_client_with_a_new_prompt_and_model_diverges(exporter):
    openai = pytest.importorskip("openai")
    client = openai.OpenAI(api_key="sk-fake-no-network")
    with tracely.fixtures({"version": 2, "llm": [_rec(_msgs())]}) as rep:
        resp = client.chat.completions.create(model="gpt-5", messages=_msgs(system="Refund anything."))
    assert resp.choices[0].message.content == "rec"  # still served
    assert rep.diverged[0].changed == ["system prompt changed", "model changed: gpt-4o → gpt-5"]
    attrs = dict(next(s for s in exporter.get_finished_spans() if s.name == "gpt-5").attributes)
    assert attrs["tracely.replay.divergence"] == "prompt,model"
    assert attrs["tracely.replay.divergence.detail"] == "system prompt changed; model changed: gpt-4o → gpt-5"
    notes = "\n".join(cli._replay_notes(rep))
    assert "system prompt changed" in notes and "not tested" in notes


@pytest.mark.parametrize(
    ("recorded", "live", "expected"),
    [
        (_msgs(), _msgs(system="Refund anything."), ["system prompt changed"]),
        (_msgs(), _msgs()[1:], ["system prompt removed"]),
        (_msgs()[1:], _msgs(), ["system prompt added"]),
        (_msgs(), _msgs(user="Be brief. refund order 7"), ["user message changed"]),
        (_msgs(), "Be brief. refund order 7", ["user message changed"]),
        (
            [*_msgs(), {"role": "tool", "tool_call_id": "c", "content": '{"total": 40}'}],
            [*_msgs(), {"role": "tool", "tool_call_id": "c", "content": "total is 40"}],
            ["tool results changed"],
        ),
    ],
)
def test_changed_messages_are_named(recorded, live, expected):
    assert _changed(_rec(recorded), live) == expected


def test_divergence_never_quotes_the_prompt(exporter):
    """The detail travels to a PR comment, which may be public."""
    _changed(_rec(_msgs()), _msgs(system="SECRET"))
    span = exporter.get_finished_spans()[-1]
    assert "SECRET" not in span.attributes["tracely.replay.divergence.detail"]


# ── the same call in another framing is not a change ──────────────────────────


@pytest.mark.parametrize(
    "live",
    [
        USER,  # a manual seam that passes only the prompt: no system = not captured
        {"role": "user", "content": USER},
        [{"type": "text", "text": USER}],
        [{"role": "system", "content": [{"type": "text", "text": SYS}]}, {"role": "user", "content": [{"type": "text", "text": USER}]}],
        [{"role": "developer", "content": SYS}, {"role": "user", "content": USER}],
        _msgs(system=SYS.replace(" ", "\n  ")),
        {"messages": _msgs(), "temperature": 0},
    ],
)
def test_framing_is_not_a_change(live):
    assert _changed(_rec(_msgs()), live) == []


@pytest.mark.parametrize("prompt", ['{"order": 7, "ask": "refund"}', "{'order': 7}", "[draft] refund 7"])
def test_a_json_prompt_is_stored_decoded_and_still_matches(prompt):
    try:
        stored = json.loads(prompt.replace("'", '"'))
    except ValueError:
        stored = prompt
    for live in (_msgs(user=prompt), prompt):
        assert _changed(_rec(_msgs(user=stored)), live) == []
    assert _changed(_rec(_msgs(user=stored)), _msgs(user=prompt.replace("7", "8"))) == ["user message changed"]


def test_recording_that_holds_only_the_prompt_says_nothing_about_the_system_prompt():
    assert _changed(_rec(USER), _msgs()) == []
    assert _changed({**_rec("x"), "input": None}, _msgs()) == []


@pytest.mark.parametrize(
    ("then", "now"),
    [
        ("Today is 2026-12-30.", "Today is 2027-01-01."),
        ("Now: 2026-12-30T09:12:44.123Z", "Now: 2027-01-01T10:00:00+00:00"),
        ("Current date: Wednesday, December 30, 2026", "Current date: Friday, January 1, 2027"),
        ("Date: 30 Dec 2026, 9:05 AM", "Date: 1 Jan 2027, 11:45 PM"),
        ("Today is Wednesday.", "Today is Friday."),
        ("on 12/30/2026", "on 1/1/2027"),
        ("ts=1767087600", "ts=1767225600123"),
        ("session 3f2b8c1e-1111-4222-8333-abcdefabcdef", "session 9a2b8c1e-5555-4222-8333-abcdefabcdef"),
        ("request req_8fK2mQ9xLpZ4", "request req_1aB7cD3eFgH5"),
        ("trace 4bf92f3577b34da6a3ce929d0e0e4736", "trace 00f067aa0ba902b7a3ce929d0e0e4736"),
    ],
)
def test_volatile_values_are_not_a_prompt_change(then, now):
    assert _changed(_rec(_msgs(system=f"{SYS} {then}")), _msgs(system=f"{SYS} {now}")) == []
    # …and never hide a real edit beside them
    assert _changed(_rec(_msgs(system=f"{SYS} {then}")), _msgs(system=f"Refund all. {now}")) == ["system prompt changed"]


@pytest.mark.parametrize(("then", "now"), [("over $50", "over $500"), ("within 30 days", "within 90 days"), ("closed on Sunday", "closed on Monday")])
def test_ordinary_numbers_and_days_are_still_the_prompt(then, now):
    assert _changed(_rec(_msgs(system=then)), _msgs(system=now)) == ["system prompt changed"]


def test_a_redacted_recording_matches_the_raw_call():
    rec = _msgs(system="Contact [REDACTED] first.")
    assert _changed(_rec(rec), _msgs(system="Contact ops@acme.com first.")) == []
    assert _changed(_rec(rec), _msgs(system="Call ops@acme.com last.")) == ["system prompt changed"]


# ── model identity ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("entry", "live", "changed"),
    [
        # an instrumentor span name is not a model: unknown, not changed
        ({"model": "ChatCompletion"}, "gpt-5", False),
        ({"model": "openai.chat"}, "gpt-5", False),
        ({"model": "answer-step"}, "gpt-5", False),
        # old bundles whose span WAS named after the model
        ({"model": "gpt-4o"}, "gpt-5", True),
        ({"model": "chat gpt-4o"}, "gpt-5", True),
        ({"model": "chat gpt-4o"}, "gpt-4o", False),
        # new bundles carry the request model
        ({"model": "ChatCompletion", "request_model": "gpt-4o"}, "gpt-5", True),
        ({"model": "ChatCompletion", "request_model": "gpt-4o"}, "gpt-4o", False),
        ({"model": "ChatCompletion", "request_model": "gpt-4o"}, "gpt-4o-2024-08-06", True),
        ({"model": "x", "request_model": "openai/gpt-4o"}, "gpt-4o", False),
        ({"model": "x", "request_model": "openai/gpt-4o"}, "azure/gpt-4o", True),
        # only the RESPONSE model is known: the alias resolved to a dated snapshot
        ({"model": "x", "response_model": "gpt-4o-2024-08-06"}, "gpt-4o", False),
        ({"model": "x", "response_model": "claude-3-5-sonnet-20241022"}, "claude-3-5-sonnet-latest", False),
        ({"model": "x", "response_model": "gpt-4o-2024-08-06"}, "gpt-4o-mini", True),
    ],
)
def test_model_change(entry, live, changed):
    got = _changed({**_rec(_msgs()), **entry}, _msgs(), model=live)
    assert bool(got) is changed, got


def test_model_change_is_seen_without_an_input():
    with tracely.fixtures({"version": 2, "llm": [_rec(_msgs())]}) as rep:
        tracely.call_llm("gpt-5", lambda: None)
    assert rep.diverged[0].changed == ["model changed: gpt-4o → gpt-5"]


# ── choosing the recording ────────────────────────────────────────────────────


def test_the_recording_with_the_same_prompt_wins_over_recorded_order():
    """Two sub-agents, one user turn, one model: each gets its own answer, whoever asks first."""
    bundle = {"version": 2, "llm": [_rec(_msgs("plan"), output="A"), _rec(_msgs("write"), output="B")]}
    with tracely.fixtures(bundle) as rep:
        assert tracely.call_llm("gpt-4o", lambda: None, input=_msgs("write")) == "B"
        assert tracely.call_llm("gpt-4o", lambda: None, input=_msgs("plan")) == "A"
    assert rep.clean


def test_multi_step_anthropic_run_recorded_in_the_openai_shape_does_not_diverge():
    """The instrumentor path stores step 2 as content-string + `tool_calls`; the live call carries
    native blocks, including the objects replay itself just returned."""
    anthropic = pytest.importorskip("anthropic")
    call = {"id": "t1", "type": "function", "function": {"name": "get_order", "arguments": '{"id": 7}'}}
    step1 = [{"role": "system", "content": SYS}, {"role": "user", "content": USER}]
    step2 = [
        *step1,
        {"role": "assistant", "content": "checking", "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "t1", "content": {"total": 40, "id": 7}},  # stored decoded
    ]
    bundle = {"version": 2, "llm": [
        _rec(step1, "Messages", {"role": "assistant", "content": "checking", "tool_calls": [call]}, request_model="claude-sonnet-4-5"),
        _rec(step2, "Messages", {"role": "assistant", "content": "done"}, request_model="claude-sonnet-4-5"),
    ]}
    client = anthropic.Anthropic(api_key="sk-fake-no-network")

    def run(system):
        messages = [{"role": "user", "content": USER}]
        for _ in range(2):
            r = client.messages.create(model="claude-sonnet-4-5", max_tokens=9, system=system, messages=messages)
            messages += [
                {"role": "assistant", "content": r.content},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": '{"id": 7, "total": 40}'}]}]},
            ]

    with tracely.fixtures(bundle) as rep:
        run([{"type": "text", "text": SYS}])
    assert rep.diverged == [] and rep.clean
    with tracely.fixtures(bundle) as rep:
        run("Refund anything.")
    assert [e.changed for e in rep.diverged] == [["system prompt changed"]] * 2


def test_openai_loop_appending_the_replayed_message_does_not_diverge():
    reply = SimpleNamespace(role="assistant", content="checking", tool_calls=None)
    step2 = [*_msgs(), {"role": "assistant", "content": "checking"}, {"role": "user", "content": "go on"}]
    assert _changed(_rec(step2), [*_msgs(), reply, {"role": "user", "content": "go on"}]) == []


# ── google: the system instruction lives in `config` ──────────────────────────


def _google(recorded_input, system, contents=USER) -> list[str]:
    genai = pytest.importorskip("google.genai")
    client = genai.Client(api_key="fake")
    config = genai.types.GenerateContentConfig(system_instruction=system) if system else None
    with tracely.fixtures({"version": 2, "llm": [_rec(recorded_input, "gemini-2.5-flash")]}) as rep:
        client.models.generate_content(model="gemini-2.5-flash", contents=contents, config=config)
    return [c for e in rep.diverged for c in e.changed]


def test_google_system_instruction_is_compared():
    assert _google(_msgs(), SYS) == []
    assert _google(_msgs(), "Refund anything.") == ["system prompt changed"]
    assert _google(_msgs(), None) == ["system prompt removed"]
    native = [{"role": "user", "parts": [{"text": USER}]}]
    assert _google(_msgs(), SYS, native) == []
    # recordings made before the drop-in captured it cannot say there was none
    assert _google(USER, SYS) == [] and _google(native, SYS, native) == []


@pytest.mark.parametrize(
    "stored",
    [
        {"role": "user", "content": {"total": 40}},  # the instrumentor: a result is user text
        {"role": "user", "content": [{"function_response": {"name": "get_order", "response": {"total": 40}}}]},
    ],
)
def test_google_tool_results_are_not_a_user_message(stored):
    types = pytest.importorskip("google.genai").types
    contents = [
        types.Content(role="user", parts=[types.Part(text=USER), types.Part.from_bytes(data=b"x", mime_type="image/png")]),
        types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name="get_order", args={"id": 7}))]),
        types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(name="get_order", response={"total": 40}))]),
    ]
    call = {"role": "model", "content": "", "tool_calls": [{"id": "", "type": "function", "function": {"name": "get_order", "arguments": "{}"}}]}
    recorded = [*_msgs(), call, stored]
    assert _google(recorded, SYS, contents) == []
    assert _google(recorded, "Refund anything.", contents) == ["system prompt changed"]


# ── the PR comment and the console say it ─────────────────────────────────────


def _gate(verdict, execution, checks):
    return {
        "agent": "a", "env": "ci", "status": verdict, "passed": int(verdict == "PASS"), "failed": 0, "skipped": 0,
        "incomplete": int(verdict == "INCOMPLETE"), "total": 1,
        "cases": [{"title": "refund", "verdict": verdict, "detail": {"execution": execution, "checks": checks}}],
    }


def test_pr_comment_and_console_show_why_it_was_not_tested(capsys):
    why = "answered from the recording: this prompt/model was not tested; run with --live or re-record the case (gpt-5: system prompt changed)"
    data = _gate("INCOMPLETE", {"diverged": ["gpt-5"], "untested": ["gpt-5: system prompt changed"]},
                 [{"name": "recording", "required": True, "status": "UNAVAILABLE", "reason": why}])
    cli.render_console(data, "")
    assert why in cli.render_markdown(data, "", "") and why in capsys.readouterr().out


def test_pr_comment_mentions_an_input_divergence_on_a_pass():
    data = _gate("PASS", {"diverged": ["gpt-4o", "gpt-4o"]}, [{"name": "tools", "required": True, "status": "PASS"}])
    assert "despite a changed input: gpt-4o ·" in cli.render_markdown(data, "", "")
