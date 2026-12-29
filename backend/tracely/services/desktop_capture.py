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
        [sys.executable, "-I", "-c", "import os;exec(os.environ.pop('DESKTOP_SOURCE'))", "capture", sys.argv[2]],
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
    archive = sys.argv[2] == "record"
    encode(archive)
    if archive and not (root / "stop").exists():
        # The archive reached its retention limit. A sequence jump lets viewers
        # attach to a fresh live-only encoder with timestamps starting at zero.
        encode(False, start_number=1000000)


def encode(archive: bool, start_number: int = 0):
    # Keep the live display sharp. Archive only a low-rate, half-size second stream.
    output = (
        "[f=hls:hls_segment_type=fmp4:hls_time=0.6:hls_list_size=8:"
        f"start_number={start_number}:"
        "hls_flags=delete_segments+temp_file+independent_segments]live.m3u8"
    )
    if archive:
        output = output.replace("[f=hls:", "[select=0,1:f=hls:")
        output += "|[select=2,1:f=mp4:movflags=+faststart]desktop.mp4"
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
            "-map",
            "0:v",
            "-map",
            "1:a",
            *(["-map", "0:v"] if archive else []),
            "-flags",
            "+global_header",
            "-tune",
            "zerolatency",
            "-sc_threshold",
            "0",
            "-maxrate",
            "4M",
            "-bufsize",
            "4M",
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
            "6",
            *(
                [
                    "-filter:v:1",
                    "fps=5,scale=640:400",
                    "-crf:v:1",
                    "32",
                    "-g:v:1",
                    "25",
                    "-threads:v:1",
                    "1",
                    "-maxrate:v:1",
                    "450k",
                    "-bufsize:v:1",
                    "900k",
                ]
                if archive
                else []
            ),
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-af",
            "aresample=async=1000:first_pts=0",
            "-f",
            "tee",
            output,
        ],
        cwd=root,
        stdin=subprocess.PIPE,
    ) as proc:
        started = time.monotonic()
        while proc.poll() is None:
            movie = root / "desktop.mp4"
            if (root / "stop").exists() or (
                archive
                and (
                    (movie.exists() and movie.stat().st_size >= 64000000)
                    or time.monotonic() - started >= 1800
                )
            ):
                proc.communicate(b"q", timeout=8)
                break
            time.sleep(0.1)
        if archive and proc.returncode == 0:
            (root / "done").touch()


def fragment(after: int):
    """Read a complete segment by number only. FFmpeg atomically renames finished files."""
    playlist = root / "live.m3u8"
    if not playlist.exists():
        return
    with playlist.open("rb") as f:
        names = f.read(4096).splitlines()
    ids = [
        int(n[4:-4])
        for n in names
        if n.startswith(b"live") and n.endswith(b".m4s") and n[4:-4].isdigit() and len(n) <= 17
    ]
    if not ids or after >= ids[-1]:
        return
    index = after + 1 if after >= 0 and after + 1 in ids else max(ids[0], ids[-1] - 1)
    with (root / "init.mp4").open("rb") as f:
        init = f.read(8192)
    with (root / f"live{index}.m4s").open("rb") as f:
        data = f.read(1048577)
    print(index, len(init), flush=True)
    sys.stdout.buffer.write(init + data)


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
    if sys.argv[1] == "fragment":
        fragment(int(sys.argv[2]))
    elif sys.argv[1] == "capture":
        capture()
    elif sys.argv[1] == "finish":
        finish()
    else:
        start()
