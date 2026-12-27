"""Shared contract for the workspace desktop and the audit target."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

WIDTH, HEIGHT = 1280, 800


class ComputerAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal[
        "screenshot",
        "launch",
        "browse",
        "move",
        "click",
        "double_click",
        "right_click",
        "drag",
        "scroll",
        "type",
        "key",
        "wait",
    ]
    app: Literal["browser", "editor", "files", "terminal", "calculator"] | None = None
    url: str | None = Field(None, max_length=2048)
    x: int | None = Field(None, ge=0, lt=WIDTH)
    y: int | None = Field(None, ge=0, lt=HEIGHT)
    end_x: int | None = Field(None, ge=0, lt=WIDTH)
    end_y: int | None = Field(None, ge=0, lt=HEIGHT)
    steps: int = Field(3, ge=-20, le=20, description="Positive scrolls down, negative up")
    text: str | None = Field(None, min_length=1, max_length=4000)
    key: str | None = Field(None, max_length=80, pattern=r"^[A-Za-z0-9_]+(\+[A-Za-z0-9_]+)*$")
    seconds: float = Field(1, ge=0.1, le=5)

    @model_validator(mode="after")
    def check_action(self):
        if self.action in ("move", "drag", "click", "double_click", "right_click", "scroll"):
            if self.x is None or self.y is None:
                raise ValueError("Specify x and y")
        if self.action == "drag" and (self.end_x is None or self.end_y is None):
            raise ValueError("Specify end_x and end_y")
        if self.action == "browse":
            url = urlsplit(self.url or "")
            if url.scheme not in ("http", "https") or not url.hostname:
                raise ValueError("Specify an HTTP(S) URL")
        if self.action in ("type", "key", "launch"):
            field = {"type": "text", "key": "key", "launch": "app"}[self.action]
            if not getattr(self, field):
                raise ValueError(f"Specify {field}")
        return self


COMPUTER = {
    "name": "computer",
    "binding": "toolbox",
    "description": (
        "Operate the Linux desktop. Every action returns a 1280x800 screenshot. Coordinates are "
        "pixels from top left. launch takes app, browse takes url (network restrictions apply), "
        "click/move/scroll take x,y, drag also takes end_x,end_y. type pastes text. key takes "
        "an X11 key or chord such as Return, ctrl+l, alt+Tab. Wait for slow applications."
    ),
    "parameters": ComputerAction.model_json_schema(),
}
