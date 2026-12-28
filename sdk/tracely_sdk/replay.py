"""Explicit recording of an agent's dedicated X11 display and PulseAudio output."""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
import warnings
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from .client import Tracely


@contextmanager
def record_desktop(
    client: Tracely,
    span: Any,
    *,
    display: str,
    monitor: str,
    size: str = "1280x800",
) -> Iterator[None]:
    """Capture an explicitly selected virtual desktop and output monitor into an open span.

    Requires FFmpeg with x11grab, PulseAudio and libx264. The MP4 is uploaded on exit,
    including when the agent fails. Use only an authorized, isolated agent environment.
    """
    if not re.fullmatch(r":[0-9]+(?:\.[0-9]+)?", display):
        raise ValueError("Select a local X11 display, for example :99")
    if not re.fullmatch(r"[\w.-]+\.monitor", monitor):
        raise ValueError("Select a PulseAudio output monitor, for example desktop.monitor")
    if not re.fullmatch(r"\d{2,4}x\d{2,4}", size):
        raise ValueError("Expected WIDTHxHEIGHT")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "desktop.mp4"
        start_ms = time.time_ns() // 1_000_000
        process = subprocess.Popen(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-nostats",
                "-probesize",
                "32",
                "-thread_queue_size",
                "32",
                "-f",
                "x11grab",
                "-framerate",
                "10",
                "-video_size",
                size,
                "-draw_mouse",
                "1",
                "-i",
                display,
                "-isync",
                "0",
                "-thread_queue_size",
                "128",
                "-f",
                "pulse",
                "-fragment_size",
                "3840",
                "-i",
                monitor,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-crf",
                "24",
                "-g",
                "20",
                "-threads",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-af",
                "aresample=async=1000",
                "-t",
                "1800",
                "-fs",
                "64000000",
                "-movflags",
                "+faststart",
                str(path),
            ],
            stdin=subprocess.PIPE,
        )
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            try:
                # Let the output monitor drain its buffered audio.
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.communicate(b"q", timeout=10)
                if process.returncode or not path.exists():
                    raise RuntimeError("FFmpeg could not capture the agent display or audio")
                client.attach_replay(span, path.read_bytes(), start_ms=start_ms)
            except Exception as exc:
                if not failed:
                    raise
                warnings.warn(f"Could not save desktop replay ({type(exc).__name__})", stacklevel=2)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                if process.stdin:
                    process.stdin.close()
