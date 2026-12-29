"""Build a week of synthetic OTLP traces for new workspaces, without sleeping or calling models.

Run via seed_demo.py, which owns the empty-workspace check. Like send_test_trace.py
we set the recorded clock directly, so a week of activity can appear on first load.
"""

from __future__ import annotations

import json
import os
import random
import secrets
import time
import urllib.request
from contextlib import contextmanager
from itertools import batched
from typing import Iterator

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import InstrumentationScope
from opentelemetry.proto.resource.v1.resource_pb2 import Resource
from opentelemetry.proto.trace.v1.trace_pb2 import ResourceSpans, ScopeSpans, Span

from sample_dialogues import WORKFLOWS, Turn, Workflow
from send_test_trace import kv

MS = 1_000_000
HOUR = 3_600_000 * MS
MODELS = ("gpt-4o-mini", "claude-3-5-sonnet", "gpt-4o", "gemini-2.5-flash", "gpt-4.1-mini")
SPECIALISTS = {
    "rail-concierge": "journey-planner",
    "incident-desk": "telemetry-analyst",
    "warehouse-planner": "stock-controller",
    "release-editor": "release-auditor",
}


def text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def user_message(flow: Workflow, turn: Turn) -> dict:
    content = [{"type": "text", "text": turn.question}]
    if turn.attachment:
        content.append(turn.attachment)
    if flow.channel == "voice":
        # A transcript-only recording, without a placeholder URL or invented audio bytes.
        content.append({"type": "audio", "mime_type": "audio/wav"})
    return {"role": "user", "content": content}


VERIFY = "Verify the request against the source records."


def catalog(flow: Workflow, turns: list[Turn]) -> list[dict]:
    specialist = SPECIALISTS.get(flow.agent)
    tools = [
        {"name": name, "description": name.replace("_", " ").capitalize()}
        for name in sorted({turn.action for turn in turns if turn.action})
    ]
    agents = [
        {
            "name": flow.agent,
            "description": flow.instruction,
            "system_prompt": flow.instruction,
            "tools": [] if specialist else tools,
        }
    ]
    if specialist:
        agents.append(
            {
                "name": specialist,
                "description": VERIFY,
                "system_prompt": VERIFY,
                "tools": tools,
            }
        )
    return agents


class Trace:
    """A turn with a virtual clock. Closing a parent always encloses all its children."""

    def __init__(self, start: int, rng: random.Random, attributes: dict):
        self.now = start
        self.rng = rng
        self.attributes = attributes
        self.id = secrets.token_bytes(16)
        self.spans: list[Span] = []
        self.parent = b""

    @contextmanager
    def step(
        self,
        kind: str,
        name: str,
        agent: str,
        prompt: object,
        result: object,
        *,
        ms: int = 0,
        error: str = "",
        attrs: dict | None = None,
    ) -> Iterator[None]:
        span = Span(
            name=name,
            trace_id=self.id,
            span_id=secrets.token_bytes(8),
            parent_span_id=self.parent,
            start_time_unix_nano=self.now,
        )
        fields = {
            **self.attributes,
            "tracely.observation.type": kind,
            "tracely.agent.id": agent,
            "tracely.input": text(prompt),
            "tracely.output": text(result),
            **(attrs or {}),
        }
        span.attributes.extend(kv(k, v) for k, v in fields.items() if v is not None)
        if error:
            span.status.code = 2
            span.status.message = error
        self.spans.append(span)
        self.parent = span.span_id
        self.now += 5 * MS
        yield
        self.now += (ms + 5) * MS
        span.end_time_unix_nano = self.now
        self.parent = span.parent_span_id

    def record(self, *args, **kwargs) -> None:
        with self.step(*args, **kwargs):
            pass

    def generate(
        self, agent: str, model: str, messages: list[dict], answer: dict, style: int
    ) -> None:
        tokens = 100 + len(text(messages)) // 4 + self.rng.randint(10, 220)
        out = max(6, len(text(answer)) // 4)
        first_ms = self.rng.randint(75, 470)
        attrs = {
            "gen_ai.request.model": model,
            "gen_ai.request.temperature": 0.2,
            "gen_ai.usage.input_tokens": tokens,
            "gen_ai.usage.output_tokens": out,
            "tracely.completion_start_time": self.now + first_ms * MS,
        }
        if len(messages) > 3:
            attrs["gen_ai.usage.cache_read_input_tokens"] = tokens // 2
        # Exercise each instrumentor's actual wire shape, including full conversation history.
        if style == 0:
            attrs.update(
                {
                    "tracely.input": None,
                    "tracely.output": None,
                    "gen_ai.input.messages": text(messages),
                    "gen_ai.output.messages": text([answer]),
                }
            )
        elif style == 1:
            attrs.update(
                {
                    "tracely.input": None,
                    "tracely.output": None,
                    "openinference.span.kind": "LLM",
                    "input.value": text(messages),
                    "output.value": text(answer),
                }
            )
        elif style == 2:
            attrs.update(
                {
                    "tracely.input": None,
                    "tracely.output": None,
                    "gen_ai.prompt": text(messages),
                    "gen_ai.completion": text(answer),
                }
            )
        self.record(
            "GENERATION",
            model,
            agent,
            messages,
            answer,
            ms=first_ms + out * self.rng.randint(9, 32),
            attrs=attrs,
        )


def tool(
    trace: Trace, agent: str, model: str, messages: list[dict], turn: Turn, style: int
) -> None:
    args = {"request": turn.question}
    if turn.attachment and "filename" in turn.attachment:
        args["file"] = turn.attachment["filename"]
    call_id = "call_" + trace.id.hex()[:10]
    call = {
        "id": call_id,
        "type": "function",
        "function": {"name": turn.action, "arguments": text(args)},
    }
    request = {
        "role": "assistant",
        "content": "",
        "tool_calls": [call],
        "finish_reason": "tool_calls",
    }
    trace.generate(agent, model, messages, request, style)
    messages.append(request)
    attrs = {"gen_ai.tool.name": turn.action, "gen_ai.tool.call.id": call_id}
    result = turn.result
    if turn.error:
        result = {"error": turn.error}
        trace.record(
            "TOOL", turn.action, agent, args, result, error=turn.error, ms=2100, attrs=attrs
        )
    if turn.result is not None:
        if turn.error:
            trace.record("EVENT", "retry", agent, result, {"attempt": 2}, ms=250)
        result = turn.result
        trace.record(
            "TOOL",
            turn.action,
            agent,
            args,
            result,
            ms=trace.rng.randint(45, 560),
            attrs={**attrs, "tracely.state.last_result": text(result)},
        )
    messages.append(
        {"role": "tool", "tool_call_id": call_id, "name": turn.action, "content": text(result)}
    )


def run_turn(
    trace: Trace,
    flow: Workflow,
    turn: Turn,
    history: list[dict],
    reply: dict,
    model: str,
    style: int,
) -> None:
    agent = flow.agent
    messages = history.copy()
    if flow.mode == "search" and turn.action:
        hits = [{"id": turn.action, "text": turn.result, "score": 0.94}] if turn.result else []
        with trace.step("CHAIN", "find_sources", agent, turn.question, hits):
            trace.record(
                "EMBEDDING",
                "text-embedding-3-small",
                agent,
                turn.question,
                {"dimensions": 1536},
                ms=62,
                attrs={
                    "gen_ai.request.model": "text-embedding-3-small",
                    "gen_ai.usage.input_tokens": len(turn.question) // 4,
                },
            )
            trace.record(
                "RETRIEVER",
                turn.action,
                agent,
                {"query": turn.question, "top_k": 3},
                hits,
                ms=trace.rng.randint(50, 310),
            )
        messages.append({"role": "system", "content": "Retrieved passages: " + text(hits)})
    elif turn.action == "check_scope":
        trace.record("GUARDRAIL", turn.action, agent, turn.question, turn.result, ms=48)
        messages.append({"role": "system", "content": "Permission decision: " + text(turn.result)})
    elif flow.mode == "team" and turn.action:
        helper = SPECIALISTS[agent]
        edge = {
            "tracely.handoff.caller_agent_id": agent,
            "tracely.handoff.callee_agent_id": helper,
            "tracely.edge.type": "delegate",
            "tracely.metadata.task": turn.question,
        }
        result = turn.result if turn.result is not None else {"error": turn.error}
        with trace.step("DELEGATE", f"delegate:{helper}", agent, turn.question, result, attrs=edge):
            with trace.step(
                "AGENT",
                helper,
                helper,
                turn.question,
                result,
                attrs={**edge, "tracely.agent.role": "specialist"},
            ):
                with trace.step("SKILL", "verify_records", helper, turn.question, result):
                    specialist_messages = [{"role": "system", "content": VERIFY}, *history[1:]]
                    tool(trace, helper, "gpt-4o-mini", specialist_messages, turn, style)
                    messages.append(
                        {"role": "system", "content": f"{helper} reported: {text(result)}"}
                    )
    elif turn.action:
        tool(trace, agent, model, messages, turn, style)

    if flow.mode == "extract" and not isinstance(turn.answer, str):
        trace.record("CHAIN", "normalize_fields", agent, turn.question, turn.answer, ms=52)
        messages.append({"role": "system", "content": "Parsed fields: " + text(turn.answer)})
    trace.generate(agent, model, messages, reply, style)
    if flow.mode == "extract" and not isinstance(turn.answer, str):
        trace.record("EVALUATOR", "validate_schema", agent, turn.answer, {"valid": True}, ms=12)


def conversation(
    flow: Workflow, turns: list[Turn], start: int, rng: random.Random, model: str, style: int
) -> list[Span]:
    thread = "sample-" + secrets.token_hex(8)
    user = "demo-" + thread[-6:]
    history = [{"role": "system", "content": flow.instruction}]
    spans = []
    for index, turn in enumerate(turns):
        message = user_message(flow, turn)
        reply = {"role": "assistant", "content": text(turn.answer), "finish_reason": "stop"}
        history.append(message)
        trace = Trace(
            start,
            rng,
            {
                "tracely.sample": True,
                "tracely.env": "prod",
                "tracely.tenant.id": flow.agent,
                "tracely.conversation.id": thread,
                "tracely.user.id": user,
                "tracely.turn.index": index,
                "tracely.turn.id": f"{thread}-{index}",
                "tracely.metadata.example": "seed_history.py",
                "tracely.metadata.channel": flow.channel,
                "tracely.metadata.workflow": flow.mode,
            },
        )
        root_attrs = {
            "tracely.agent.role": "orchestrator" if flow.mode == "team" else "assistant",
            "tracely.agent.version": "v2" if style % 2 else "v1",
            "tracely.trace.name": turn.action or flow.agent,
            "tracely.agents": text(catalog(flow, turns)) if index == 0 else None,
            "tracely.state.turn": str(index + 1),
        }
        with trace.step("AGENT", flow.agent, flow.agent, message, reply, attrs=root_attrs):
            run_turn(trace, flow, turn, history, reply, model, style)
        history.append(reply)
        spans.extend(trace.spans)
        start = trace.now + rng.randint(12, 90) * 1000 * MS
    return spans


def export(spans: list[Span]) -> ExportTraceServiceRequest:
    return ExportTraceServiceRequest(
        resource_spans=[
            ResourceSpans(
                resource=Resource(attributes=[kv("service.name", "workspace-samples")]),
                scope_spans=[
                    ScopeSpans(scope=InstrumentationScope(name="tracely.samples"), spans=spans)
                ],
            )
        ]
    )


def post(path: str, data: bytes, content_type: str) -> None:
    request = urllib.request.Request(
        os.environ["TRACELY_API"].rstrip("/") + path,
        data=data,
        headers={
            "Content-Type": content_type,
            "Authorization": f"Bearer {os.environ['TRACELY_KEY']}",
        },
    )
    with urllib.request.urlopen(request, timeout=15):
        pass


def batches(now: int) -> Iterator[ExportTraceServiceRequest]:
    """Vary traffic and mix agent families even on page one. Never split a thread between posts."""
    rng = random.Random(42)
    threads = []
    for flow in WORKFLOWS:
        for turns in flow.conversations:
            threads.append((flow, turns))
    rng.shuffle(threads)
    for batch in batched(enumerate(threads), 10):
        spans = []
        for i, (flow, turns) in batch:
            # Ten minutes of headroom for follow-ups. Even the oldest thread fits free retention.
            age = 1 / 6 + 165 * (i / len(threads)) ** 1.5
            start = now - int(age * HOUR)
            spans.extend(conversation(flow, turns, start, rng, rng.choice(MODELS), i % 4))
        yield export(spans)


def main() -> None:
    for batch in batches(time.time_ns()):
        post("/v1/traces", batch.SerializeToString(), "application/x-protobuf")
    print(
        f"Seeded {sum(len(flow.conversations) for flow in WORKFLOWS)} conversations across {len(WORKFLOWS)} agents."
    )


if __name__ == "__main__":
    main()
