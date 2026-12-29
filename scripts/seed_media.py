"""Seed one agent run per medium: image, computer use, video and voice. No model is called.

    make seed-media        # adds a fresh set on every run
    # `make demo` includes it for an empty workspace

The media in `sample_media/` is synthetic: rendered pages and drawings, and espeak-ng voices.
Images and audio travel inline in the spans. The two MP4s are uploaded as recordings, and the
spans of those runs follow the recording's clock, so clicking an action seeks to that moment.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import secrets
import time
from base64 import b64encode
from pathlib import Path

from opentelemetry.proto.trace.v1.trace_pb2 import Span

from seed_history import MS, Trace, export, post, text

MEDIA = Path(__file__).with_name("sample_media")
SECOND = 1000 * MS
MINUTE = 60 * SECOND
RECORDINGS = ("booking.mp4", "dock.mp4")


def encoded(name: str) -> str:
    return b64encode((MEDIA / name).read_bytes()).decode()


def image(name: str) -> dict:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": encoded(name)},
    }


def audio(name: str) -> dict:
    return {"type": "input_audio", "input_audio": {"data": encoded(name), "format": "mp3"}}


def blocks(words: str, *media: dict) -> list[dict]:
    """Text first, always: a judge reads a block list's text, or its raw base64 if it has none."""
    return [{"type": "text", "text": words}, *media]


def message(role: str, words: str, *media: dict) -> dict:
    return {"role": role, "content": blocks(words, *media)}


def recording(name: str, start: int) -> dict:
    """The attributes `Tracely.attach_replay` sets. An upload is addressed by its SHA-256."""
    return {
        "tracely.metadata.replay_asset": hashlib.sha256((MEDIA / name).read_bytes()).hexdigest(),
        "tracely.metadata.replay_start_ms": start // MS,
    }


class Run(Trace):
    """One turn of one agent, on a clock that can be moved to a moment of a recording."""

    def __init__(self, start: int, agent: str, thread: str, medium: str, turn: int = 0):
        super().__init__(
            start,
            random.Random(0),
            {
                "tracely.sample": True,
                "tracely.env": "prod",
                "tracely.tenant.id": agent,
                "tracely.conversation.id": thread,
                "tracely.user.id": "demo-" + thread[-6:],
                "tracely.turn.index": turn,
                "tracely.turn.id": f"{thread}-{turn}",
                "tracely.metadata.example": "seed_media.py",
                "tracely.metadata.medium": medium,
            },
        )
        self.start = start
        self.agent = agent

    def at(self, seconds: float) -> None:
        moment = self.start + int(seconds * SECOND)
        assert moment >= self.now, "steps would overlap"
        self.now = moment

    def root(self, prompt: dict, reply: dict, title: str, **attrs):
        fields = {"tracely.trace.name": title, "tracely.agent.version": "v1", **attrs}
        return self.step("AGENT", self.agent, self.agent, prompt, reply, attrs=fields)

    def model(self, model: str, prompt: object, reply: object, ms: int, used: tuple) -> None:
        attrs = {
            "gen_ai.request.model": model,
            "gen_ai.usage.input_tokens": used[0],
            "gen_ai.usage.output_tokens": used[1],
        }
        self.record("GENERATION", model, self.agent, prompt, reply, ms=ms, attrs=attrs)

    def tool(self, request: dict, result: object, ms: int) -> dict:
        tool_call = request["tool_calls"][0]
        function = tool_call["function"]
        name = function["name"]
        attrs = {"gen_ai.tool.name": name, "gen_ai.tool.call.id": tool_call["id"]}
        self.record(
            "TOOL", name, self.agent, json.loads(function["arguments"]), result, ms=ms, attrs=attrs
        )
        # Keep the full media on the tool span and carry its text description into later calls.
        content = result[:1] if isinstance(result, list) else text(result)
        return {"role": "tool", "tool_call_id": tool_call["id"], "name": name, "content": content}


def call(name: str, args: dict, words: str = "") -> dict:
    function = {"name": name, "arguments": text(args)}
    return {
        "role": "assistant",
        "content": words,
        "tool_calls": [
            {"id": "call_" + secrets.token_hex(5), "type": "function", "function": function}
        ],
    }


def thread_id() -> str:
    return "sample-" + secrets.token_hex(8)


def image_run(start: int) -> list[Span]:
    """An image in, then an edited image back out."""
    thread, agent, model = thread_id(), "expense-auditor", "gpt-4o"
    ask = message(
        "user", "Can I claim this team dinner? There were three of us.", image("receipt.jpg")
    )
    answer = message(
        "assistant",
        "You can claim **£133.88** of the £187.88. The £48.00 Rioja and its £6.00 share of the "
        "service charge are not reimbursable. That leaves £44.63 a head, under the £45 limit.",
    )
    lines = {
        "merchant": "Lantern & Rye",
        "covers": 3,
        "subtotal": 167.00,
        "service": 20.88,
        "total": 187.88,
        "alcohol": 48.00,
    }
    system = {
        "role": "system",
        "content": "Check receipt items against the expense policy. Explain exclusions.",
    }
    first = Run(start, agent, thread, "image")
    with first.root(ask, answer, "Check a dinner receipt"):
        request = call("check_policy", lines)
        first.model(model, [system, ask], request, 2100, (1240, 74))
        result = first.tool(
            request,
            {"claimable": 133.88, "excluded": ["alcohol"], "per_head": 44.63, "limit": 45},
            90,
        )
        first.model(model, [system, ask, request, result], answer, 1300, (1390, 62))

    follow = message("user", "Mark the line I can't claim so I can send it to finance.")
    marked = image("receipt-flagged.jpg")
    done = message("assistant", "The wine line is outlined in red.", marked)
    edit = {"line": "1 Rioja Reserva", "note": "Alcohol: not reimbursable"}
    second = Run(first.now + 40 * SECOND, agent, thread, "image", 1)
    with second.root(follow, done, "Annotate the receipt"):
        history = [system, ask, answer, follow]
        request = call("annotate_image", edit)
        second.model(model, history, request, 900, (1480, 31))
        result = second.tool(request, blocks("Annotated receipt", marked), 640)
        second.model(model, [*history, request, result], done, 700, (2210, 14))
    return first.spans + second.spans


def computer_run(start: int) -> list[Span]:
    """A desktop agent: a screenshot after every action, plus the recording of the session."""
    agent, model = "booking-operator", "claude-sonnet-4-5"
    ask = message("user", "Move Ada Okafor's Chart Room booking from Thursday 14 to Friday 15 Jan.")
    answer = message(
        "assistant",
        "Booking **HB-2207** is now on Fri 15 Jan 2027, 10:00–12:00 in the Chart Room. "
        "The page confirmed the change.",
    )
    # (second in the recording, action, what the model said, screenshot after it)
    actions = [
        (1.0, {"action": "screenshot"}, "I'll look at the bookings page.", 1),
        (2.5, {"action": "left_click", "x": 420, "y": 144}, "Search for the member.", 2),
        (3.5, {"action": "type", "text": "Okafor"}, "", 3),
        (6.5, {"action": "left_click", "x": 360, "y": 254}, "One match, HB-2207. Open it.", 4),
        (8.5, {"action": "left_click", "x": 332, "y": 436}, "Thursday 14. Reschedule.", 5),
        (10.5, {"action": "left_click", "x": 1076, "y": 337}, "Pick Friday 15.", 6),
        (12.5, {"action": "left_click", "x": 1150, "y": 516}, "Save the change.", 7),
        (14.5, {"action": "screenshot"}, "Check that it was saved.", 7),
    ]
    run = Run(start, agent, thread_id(), "computer")
    with run.root(ask, answer, "Reschedule a booking", **recording("booking.mp4", start)):
        history = [
            {
                "role": "system",
                "content": "Find the requested booking. Verify the saved date before confirming.",
            },
            ask,
        ]
        for second, action, words, frame in actions:
            run.at(second - 0.8)
            request = call("computer", action, words)
            run.model(model, history, request, 700, (1650, 48))
            run.at(second)
            shot = blocks(f"Screenshot after {action['action']}", image(f"booking-{frame}.jpg"))
            result = run.tool(request, shot, 1200 if action["action"] == "type" else 150)
            history.extend([request, result])
        run.at(15.2)
        run.model(model, history, answer, 1200, (1720, 52))
    return run.spans


def video_run(start: int) -> list[Span]:
    """An agent watching a camera. Its frame checks sit at the same second as in the clip."""
    agent, model = "dock-monitor", "gemini-2.5-flash"
    clip = {"type": "input_file", "filename": "cam-03-0642.mp4", "mime_type": "video/mp4"}
    ask = message("user", "Watch camera 3 for this run. Was any parcel damaged?", clip)
    answer = message(
        "assistant",
        "Yes, one. At **00:07** a parcel tips off the belt between docks 2 and 3 and lands on its "
        "corner, which is crushed. The other parcels pass undamaged.",
        image("dock-3.jpg"),
    )
    checks = [
        (6.5, 1, {"parcels_on_belt": 5, "event": None}),
        (7.4, 2, {"parcels_on_belt": 4, "event": "parcel falling"}),
        (9.0, 3, {"parcels_on_floor": 1, "event": "corner crushed"}),
    ]
    run = Run(start, agent, thread_id(), "video")
    with run.root(ask, answer, "Review a dock camera clip", **recording("dock.mp4", start)):
        history = [
            {
                "role": "system",
                "content": "Inspect the clip for damage and report confirmed incidents.",
            },
            ask,
        ]
        for second, frame, found in checks:
            request = call("sample_frame", {"camera": 3, "second": second})
            run.at(second - 0.5)
            run.model(model, history, request, 350, (4180, 22))
            run.at(second)
            result = run.tool(request, blocks(text(found), image(f"dock-{frame}.jpg")), 220)
            history.extend([request, result])
        ticket = {"camera": 3, "second": 7, "reason": "Parcel fell from the belt, corner crushed"}
        request = call("open_damage_report", ticket)
        run.model(model, history, request, 420, (4560, 32))
        run.at(10)
        result = run.tool(request, {"report": "DR-118", "status": "open"}, 130)
        run.model(model, [*history, request, result], answer, 1500, (5020, 58))
    return run.spans


def voice_run(start: int) -> list[Span]:
    """A phone call: each turn is heard, transcribed, answered and spoken."""
    thread, agent = thread_id(), "delivery-line"
    turns = [
        (
            "Hi, my dishwasher is due tomorrow, order four one seven, but I won't be home. "
            "Can you move it?",
            "I found order four seventeen, a dishwasher arriving tomorrow. I can offer Thursday "
            "morning or Friday afternoon. Which suits you?",
            "find_order",
            {"order": "417"},
            {"item": "dishwasher", "slots": ["Thu 08:00-12:00", "Fri 13:00-17:00"]},
        ),
        (
            "Friday afternoon please. And the buzzer is broken, so the driver should phone me.",
            "Done. Your delivery is now Friday, between one and five. I added a note asking the "
            "driver to phone when they arrive.",
            "move_delivery",
            {"order": "417", "slot": "Fri 13:00-17:00", "note": "Buzzer broken, phone on arrival"},
            {"order": "417", "slot": "Fri 13:00-17:00", "status": "confirmed"},
        ),
    ]
    spans = []
    history = [
        {
            "role": "system",
            "content": "Confirm the delivery slot with the caller before rescheduling. Record driver instructions.",
        }
    ]
    for index, (heard, said, name, args, result) in enumerate(turns):
        speech, voice = audio(f"caller-{index + 1}.mp3"), audio(f"agent-{index + 1}.mp3")
        ask, answer = message("user", heard, speech), message("assistant", said, voice)
        history.append(message("user", heard))
        run = Run(start, agent, thread, "voice", index)
        with run.root(ask, answer, name.replace("_", " ").capitalize()):
            listen = message("user", "Transcribe this call.", speech)
            run.model("gpt-4o-transcribe", listen, heard, 480, (72, 24))
            request = call(name, args)
            run.model("gpt-4o-mini", history, request, 520, (310, 28))
            outcome = run.tool(request, result, 160)
            reply = message("assistant", said)
            run.model("gpt-4o-mini", [*history, request, outcome], reply, 610, (380, 36))
            run.model("gpt-4o-mini-tts", said, answer, 740, (36, 190))
        history.append(reply)
        spans += run.spans
        start = run.now + 9 * SECOND
    return spans


def runs(now: int) -> list[list[Span]]:
    return [
        image_run(now - 24 * MINUTE),
        computer_run(now - 18 * MINUTE),
        video_run(now - 12 * MINUTE),
        voice_run(now - 6 * MINUTE),
    ]


def main() -> None:
    os.environ.setdefault("TRACELY_API", "http://localhost:8000")
    os.environ.setdefault("TRACELY_KEY", "tracely_dev_key")
    for name in RECORDINGS:
        post("/api/replay-media", (MEDIA / name).read_bytes(), "video/mp4")
    for spans in runs(time.time_ns()):
        post("/v1/traces", export(spans).SerializeToString(), "application/x-protobuf")
        print(f"  {spans[0].name:<17} trace {spans[0].trace_id.hex()}")


if __name__ == "__main__":
    main()
