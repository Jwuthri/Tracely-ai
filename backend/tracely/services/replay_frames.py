"""Temporary desktop PNGs, separate from immutable seed and user attachments."""

import re
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

import structlog

from tracely.domain.audit import media
from tracely.infrastructure.blob import s3
from tracely.services.replay_media import MAX_BYTES

log = structlog.get_logger()
# A frame handle contains the rollout UUID and a rollout-local fingerprint.
FRAME = re.compile(r"f4a0([0-9a-f]{32})([0-9a-f]{28})")
POINTER = re.compile(rb"video:([0-9a-f]{64}):([0-9]{1,10})")


def frame_path(asset: str) -> str:
    match = FRAME.fullmatch(asset)
    if not match:
        raise ValueError("invalid desktop frame")
    return f"frames/{UUID(hex=match[1])}/{match[2]}"


def store(project: str, rollout: str, data: bytes, name: str) -> dict:
    ref = media.make_ref(data, name)
    asset = "f4a0" + UUID(rollout).hex + ref["asset"][:28]
    ref["asset"] = asset
    s3.put_blob(s3.audit_blob_key(project, frame_path(asset)), data, ref["mime"])
    return ref


def _png(path: Path, offset: int | None) -> bytes:
    # No URLs or input options supplied by the sandbox. Seek in a local MP4 only.
    args = ["-f", "mov", "-ss", str(offset / 1000)] if offset is not None else ["-f", "png_pipe"]
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-max_alloc",
            "67108864",
            "-protocol_whitelist",
            "file",
            "-threads",
            "1",
            *args,
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-an",
            "-vf",
            "scale=480:300:flags=area:sws_dither=none,format=rgb8"
            if offset is None
            else "scale=640:400",
            "-threads",
            "1",
            "-c:v",
            "png",
            "-f",
            "image2pipe",
            "pipe:1",
        ],
        capture_output=True,
        timeout=6,
        check=True,
    )
    if media.sniff(result.stdout) != "image/png":
        raise ValueError("No frame at this time")
    return result.stdout


def _video(project: str, asset: str, directory: str) -> Path:
    path = Path(directory) / asset
    if not path.exists():
        data = s3.get_blob(s3.audit_blob_key(project, "recordings/" + asset))
        if len(data) > MAX_BYTES:
            raise ValueError("Oversized replay")
        path.write_bytes(data)
    return path


def read(project: str, asset: str) -> bytes:
    if FRAME.fullmatch(asset):
        try:
            data = s3.get_blob(s3.audit_blob_key(project, frame_path(asset)))
        except Exception:
            # A legacy content hash can also begin with the frame prefix.
            return s3.get_blob(s3.audit_blob_key(project, "assets/" + asset))
        pointer = POINTER.fullmatch(data)
        if not pointer:
            return data
        with tempfile.TemporaryDirectory() as directory:
            return _png(_video(project, pointer[1].decode(), directory), int(pointer[2]))
    return s3.get_blob(s3.audit_blob_key(project, "assets/" + asset))


def compact(project: str, rollout: str, nodes, clips: list[dict]) -> None:
    """Only after judging and durable completion. Never discard the PNG on failed conversion."""
    seen = set()
    with tempfile.TemporaryDirectory() as directory:
        for node in nodes:
            if node.get("role") != "tool" or node.get("name") != "computer":
                continue
            for ref in node.get("attachments") or []:
                asset = ref.get("asset", "")
                match = FRAME.fullmatch(asset)
                if not match or str(UUID(hex=match[1])) != rollout or asset in seen:
                    continue
                seen.add(asset)
                try:
                    key = s3.audit_blob_key(project, frame_path(asset))
                    at = int(node["ts_ns"]) // 1_000_000
                    clip = next((c for c in reversed(clips) if c["start_ms"] <= at), None)
                    if clip and re.fullmatch("[0-9a-f]{64}", clip["asset"]):
                        offset = at - clip["start_ms"]
                        try:
                            _png(_video(project, clip["asset"], directory), offset)
                        except (ValueError, subprocess.SubprocessError):
                            pass  # Recording ended early. Keep a small still instead.
                        else:
                            pointer = f"video:{clip['asset']}:{offset}".encode()
                            s3.put_blob(key, pointer, "application/octet-stream")
                            continue
                    raw = s3.get_blob(key)
                    if media.sniff(raw) == "image/png":
                        path = Path(directory) / "input.png"
                        path.write_bytes(raw)
                        small = _png(path, None)
                        if len(small) < len(raw):
                            s3.put_blob(key, small, "image/png")
                except Exception as exc:
                    log.warning(
                        "replay_compaction_failed", rollout_id=rollout, error=type(exc).__name__
                    )
