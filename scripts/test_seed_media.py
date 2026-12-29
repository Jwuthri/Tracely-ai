"""Offline checks on the media runs, through the parser that ingests them."""

import hashlib
import json

import seed_media
from tracely.domain.evaluation.text import content_text
from tracely.otel import parse_otlp_traces

NOW = 1_798_000_000 * 10**9


def test_media_survives_ingest_and_follows_the_recording():
    runs = {}
    for spans in seed_media.runs(NOW):
        payload = seed_media.export(spans).SerializeToString()
        assert len(payload) < 1_000_000
        rows = parse_otlp_traces(payload, "p")
        assert all(row["end_time"].timestamp() < NOW / 1e9 for row in rows)
        # A judge gets each step's words, never its base64.
        assert all(len(content_text(row[io])) < 1000 for row in rows for io in ("input", "output"))
        runs[rows[0]["metadata"]["tracely.metadata.medium"]] = rows
    assert set(runs) == {"image", "computer", "video", "voice"}

    roots = {medium: [r for r in rows if r["is_app_root"]] for medium, rows in runs.items()}
    assert [len(roots[m]) for m in ("image", "computer", "video", "voice")] == [2, 1, 1, 2]
    for medium, block in {"image": "image", "voice": "input_audio"}.items():
        content = json.loads(roots[medium][0]["input"])["content"]
        assert content[1]["type"] == block

    desktop = [r for r in runs["computer"] if r["name"] == "computer"]
    assert len(desktop) == 8
    assert all("image/jpeg" in r["output"] for r in desktop)

    for medium, name, seconds in (("computer", "booking.mp4", 17), ("video", "dock.mp4", 14)):
        meta = roots[medium][0]["metadata"]
        clip = (seed_media.MEDIA / name).read_bytes()
        assert clip[4:8] == b"ftyp"
        assert meta["tracely.metadata.replay_asset"] == hashlib.sha256(clip).hexdigest()
        began = int(meta["tracely.metadata.replay_start_ms"]) / 1000
        ends = [r["end_time"].timestamp() - began for r in runs[medium]]
        assert 0 < min(ends) and max(ends) <= seconds


def test_media_chat_keeps_prior_turns_and_links_tool_results():
    for spans in seed_media.runs(NOW):
        rows = parse_otlp_traces(seed_media.export(spans).SerializeToString(), "p")
        tool_ids = {row["tool_call_id"] for row in rows if row["type"] == "TOOL"}
        seen = set()
        for row in rows:
            if row["type"] != "GENERATION" or row["model_id"] in (
                "gpt-4o-transcribe",
                "gpt-4o-mini-tts",
            ):
                continue
            messages = json.loads(row["input"])
            assert messages[0]["role"] == "system"
            assert sum(m["role"] == "user" for m in messages) == row["turn_index"] + 1
            for i, msg in enumerate(messages):
                if msg["role"] == "tool":
                    assert msg["tool_call_id"] == messages[i - 1]["tool_calls"][0]["id"]
                    seen.add(msg["tool_call_id"])
        assert seen == tool_ids
