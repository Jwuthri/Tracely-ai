"""Runs inside the sandbox as dev. Capture only its virtual display and Pulse monitor."""

import os
import subprocess
import sys
import time
from pathlib import Path

root = Path("/tmp/desktop-capture")


def start():
    root.mkdir(mode=0o700)
    subprocess.run(
        ["pulseaudio", "--start", "--exit-idle-time=-1", "--disable-shm=yes"], check=True
    )
    subprocess.run(
        ["pactl", "load-module", "module-null-sink", "sink_name=desktop", "rate=48000"],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    subprocess.run(["pactl", "set-default-sink", "desktop"], check=True)
    subprocess.Popen(
        [sys.executable, "-I", "-c", sys.argv[1], "capture"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def capture():
    while not (root / "stop").exists():
        if subprocess.call(["xdotool", "getmouselocation"]) == 0:
            break
        time.sleep(0.1)
    else:
        return
    (root / "epoch").write_text(str(time.time_ns() // 1_000_000))
    with subprocess.Popen(
        [
            "ffmpeg",
            "-nostats",
            "-loglevel",
            "error",
            "-probesize",
            "32",
            "-thread_queue_size",
            "32",
            "-f",
            "x11grab",
            "-draw_mouse",
            "1",
            "-framerate",
            "10",
            "-video_size",
            "1280x800",
            "-i",
            ":99",
            "-isync",
            "0",
            "-thread_queue_size",
            "128",
            "-f",
            "pulse",
            "-fragment_size",
            "3840",
            "-i",
            "desktop.monitor",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-threads",
            "2",
            "-crf",
            "24",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "20",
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
            str(root / "desktop.mp4"),
        ],
        stdin=subprocess.PIPE,
    ) as proc:
        while proc.poll() is None:
            if (root / "stop").exists():
                proc.communicate(b"q", timeout=8)
                break
            time.sleep(0.1)
        if proc.returncode == 0:
            (root / "done").touch()


def finish():
    time.sleep(2)  # Drain the virtual sink before asking the encoder to finish.
    (root / "stop").touch()
    for _ in range(100):
        if (root / "done").exists():
            print(int((root / "epoch").read_text()), flush=True)
            with (root / "desktop.mp4").open("rb") as stream:
                sys.stdout.buffer.write(stream.read(67108865))
            return
        time.sleep(0.1)
    sys.exit(1)


if __name__ == "__main__":
    os.environ.update(DISPLAY=":99", XDG_RUNTIME_DIR="/tmp/runtime-dev")
    Path(os.environ["XDG_RUNTIME_DIR"]).mkdir(mode=0o700, exist_ok=True)
    if sys.argv[1] == "capture":
        capture()
    elif sys.argv[1] == "finish":
        finish()
    else:
        start()
