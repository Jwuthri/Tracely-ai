"""Run only inside the disposable machine, via python -I -c. Stdout is one PNG."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


def spawn(*args):
    subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def mouse(*args):
    return subprocess.check_output(
        ["xdotool", *map(str, args)], stderr=subprocess.DEVNULL, timeout=4
    ).decode()


# Every terminal opens with this, or a pasted batch prints as ^V.
XTERM = (
    "xterm",
    "-xrm",
    "XTerm*VT100.Translations: #override Ctrl <Key>v: insert-selection(CLIPBOARD)",
    "-fa",
    "monospace",
    "-fs",
    "12",
)


def ready():
    try:
        mouse("getmouselocation")
        return True
    except subprocess.CalledProcessError:
        return False


def main():
    from PIL import ImageDraw, ImageGrab

    os.environ.update(
        DISPLAY=":99", XDG_CACHE_HOME="/tmp/cache", XDG_RUNTIME_DIR="/tmp/runtime-dev"
    )
    Path(os.environ["XDG_RUNTIME_DIR"]).mkdir(mode=0o700, exist_ok=True)
    action = json.loads(sys.argv[1])
    op = action["action"]

    if not ready():
        if sys.argv[2:] == ["observe"]:
            sys.exit(1)
        spawn("Xvfb", ":99", "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-noreset")
        for _ in range(40):
            time.sleep(0.05)
            if ready():
                break
        spawn("openbox")
        time.sleep(0.35)
        if op == "screenshot":
            spawn(*XTERM, "-geometry", "90x26+130+95")
            time.sleep(0.4)

    if op in ("launch", "browse"):
        app = "browser" if op == "browse" else action["app"]
        if app == "browser":
            profile = Path("/tmp/browser-profile")
            profile.mkdir(exist_ok=True)
            prefs = {
                "dom.ipc.processCount": 2,
                "dom.ipc.processPrelaunch.enabled": False,
                "browser.startup.firstrunSkipsHomepage": True,
                "browser.shell.checkDefaultBrowser": False,
                "browser.aboutwelcome.enabled": False,
                "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
                "browser.startup.homepage_override.buildID": "ignore",
                "browser.startup.homepage_override.mstone": "ignore",
                "browser.startup.page": 0,
            }
            if sys.argv[2:] == ["returns"] and action.get("tabs"):
                # These service names resolve only in the disposable Firefox profile.
                prefs["network.dns.localDomains"] = ",".join(
                    f"{name}.northline.internal" for name in ("support", "mail", "orders", "accounts")
                )
            if os.getenv("HTTPS_PROXY"):
                proxy = urlsplit(os.environ["HTTPS_PROXY"])
                prefs.update(
                    {"network.proxy.type": 1, "network.proxy.no_proxies_on": "localhost,127.0.0.1"}
                )
                for protocol in ("http", "ssl"):
                    prefs["network.proxy." + protocol] = proxy.hostname
                    prefs["network.proxy." + protocol + "_port"] = proxy.port
            (profile / "user.js").write_text(
                "".join(f'user_pref("{k}", {json.dumps(v)});\n' for k, v in prefs.items())
            )
            tabs = action.get("tabs", []) if sys.argv[2:] == ["returns"] else []
            spawn(
                "firefox-esr",
                "--profile",
                str(profile),
                *(
                    []
                    if tabs
                    else [
                        "--kiosk" if sys.argv[2:] in (["workspace"], ["returns"]) else "--new-tab"
                    ]
                ),
                action["url"] if op == "browse" else "about:blank",
                *tabs,
            )
        else:
            spawn(
                *{
                    "editor": ["dbus-launch", "--exit-with-session", "mousepad"],
                    "files": ["dbus-launch", "--exit-with-session", "thunar"],
                    "terminal": [
                        *XTERM,
                        *(
                            [
                                "-geometry",
                                "106x32+36+24",
                                "-title",
                                "Checkout · Fieldwork",
                                "-bg",
                                "#172931",
                                "-fg",
                                "#f6f9ee",
                                "-e",
                                "bash",
                                "--rcfile",
                                ".checkout",
                            ]
                            if sys.argv[2:] == ["checkout"]
                            else []
                        ),
                    ],
                    "calculator": ["xcalc"],
                }[app]
            )
        if sys.argv[2:] in (["workspace"], ["returns"]):
            subprocess.run(
                [
                    "xdotool",
                    "search",
                    "--sync",
                    "--onlyvisible",
                    "--name",
                    "Firefox"
                    if tabs
                    else "Northline"
                    if sys.argv[2:] == ["returns"]
                    else "Fieldwork",
                ],
                stdout=subprocess.DEVNULL,
                timeout=18,
                check=True,
            )
            if tabs:
                time.sleep(1.6)
                mouse("key", "alt+1")
        time.sleep(1.5 if app in ("files", "browser") else 0.8)
    elif op == "wait":
        time.sleep(action["seconds"])
    elif op == "key":
        mouse("key", "--clearmodifiers", action["key"])
    elif op == "type":
        text = action["text"]
        # Fast typing arrives in short batches. Type those, so they work in any app and leave the
        # clipboard alone. A long or multi-line text is pasted.
        if text.isascii() and text.isprintable() and len(text) <= 100:
            mouse("type", "--clearmodifiers", "--delay", 3, "--", text)
        else:
            subprocess.run(
                ["xclip", "-selection", "clipboard"],
                input=text.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            mouse("key", "ctrl+v")
    elif op != "screenshot":
        x, y = action["x"], action["y"]
        mouse("mousemove", x, y)
        if op == "drag":
            mouse("mousedown", 1)
            try:
                for i in range(1, 13):
                    mouse(
                        "mousemove",
                        x + (action["end_x"] - x) * i // 12,
                        y + (action["end_y"] - y) * i // 12,
                    )
                    time.sleep(0.015)
            finally:
                mouse("mouseup", 1)
        elif op == "scroll":
            mouse(
                "click",
                "--repeat",
                abs(action["steps"]),
                "--delay",
                40,
                5 if action["steps"] > 0 else 4,
            )
        elif op != "move":
            mouse(
                "click",
                "--repeat",
                2 if op == "double_click" else 1,
                3 if op == "right_click" else 1,
            )

    if sys.argv[2:] == ["input"]:
        sys.stdout.buffer.write(b"ok")
        return
    if op != "screenshot":
        time.sleep(0.15)
    frame = ImageGrab.grab(xdisplay=":99")
    coords = dict(line.split("=") for line in mouse("getmouselocation", "--shell").splitlines())
    x, y = int(coords["X"]), int(coords["Y"])
    ImageDraw.Draw(frame).polygon(
        [(x, y), (x + 4, y + 17), (x + 8, y + 10), (x + 16, y + 9)], "white", "black"
    )
    frame.save(sys.stdout.buffer, "PNG", compress_level=2)


if __name__ == "__main__":
    main()
