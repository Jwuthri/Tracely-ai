# `add_cache_markers` is derived from Inspect AI (`model/_providers/openrouter.py`,
# `_add_anthropic_cache_markers` and `_mark_last_content_block`), whose licence asks that this
# notice travel with it:
#
# MIT License
#
# Copyright (c) 2024 UK AI Security Institute
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Prompt caching on OpenRouter: Anthropic cache breakpoints and the sticky-routing header.

Every audit turn resends the whole history. OpenAI, Gemini and most other upstreams cache a
repeated prefix by themselves; Claude caches only up to a `cache_control` breakpoint, a marker on
a content block or OpenRouter's top-level field, and OpenRouter forwards both to every Anthropic
route (Anthropic, Bedrock, Vertex). Without them a growing history is billed at the full input
price on every turn.

Pure: the body handed in, and the caller's messages inside it, are never changed — they are the
audit's checkpointed history, and a marker written there would be stored and emitted with it.
"""

from __future__ import annotations

import re
from typing import Any

# OpenRouter routes a session back to the upstream that served it, whose cache is warm. Without an
# id it derives the key by hashing the opening messages, so the id makes routing sticky from the
# first request rather than from the first cache hit (OpenRouter's prompt-caching guide; Inspect
# sends the sample's id the same way). At most 256 characters.
SESSION_HEADER = "x-session-id"

_EPHEMERAL = {"type": "ephemeral"}  # the five-minute cache, Anthropic's default
# Claude models older than prompt caching (Inspect's gate for its direct Anthropic provider).
_UNCACHEABLE = re.compile(r"claude-3-sonnet|claude-2|claude-instant")


def _marked(block: dict[str, Any]) -> dict[str, Any]:
    return {**block, "cache_control": dict(_EPHEMERAL)}


def _with_last_block_marked(message: dict[str, Any], *, convert_string: bool) -> dict[str, Any]:
    """`message` with its last content block marked. String content becomes one text block only
    with `convert_string`: safe for a system message, not for a tool result, whose string content
    the upstream translates into a `tool_result` as it is."""
    content = message.get("content")
    if isinstance(content, list) and content and isinstance(content[-1], dict):
        return {**message, "content": [*content[:-1], _marked(content[-1])]}
    if convert_string and isinstance(content, str) and content:
        return {**message, "content": [_marked({"type": "text", "text": content})]}
    return message


def add_cache_markers(body: dict[str, Any]) -> dict[str, Any]:
    """`body` (an OpenAI-shape chat-completions request) with Anthropic cache breakpoints, for an
    `anthropic/*` model id (routing variants such as `:nitro` included); any other body as it is.

    At most three of Anthropic's four breakpoints. Two are explicit markers, placed as Inspect
    places them:

    - the last block of the last system message (string content becomes one text block). The
      cached prefix runs tools → system → messages, so this one caches the tool definitions too;
    - the penultimate block of the last message when its content is a list of two or more
      blocks, else the last block of the previous message when that content is already a list.
      String content there is left alone: it may be a tool result.

    The third is OpenRouter's automatic caching, a top-level `cache_control`: the upstream puts
    that breakpoint on the last cacheable block and moves it forward as the history grows. It is
    what caches a history of plain-string messages, which the rolling marker above never reaches,
    and a body with no system message. It never lands on an explicit marker, as neither of those
    is on the last block.

    Inspect also marks the last tool definition, at the top level of the tool object. OpenRouter
    documents markers on content blocks only, so no tool marker is sent here; the automatic
    breakpoint caches the tools as part of the prefix.
    """
    model = str(body.get("model") or "")
    if not model.startswith("anthropic/") or _UNCACHEABLE.search(model):
        return body
    messages = list(body.get("messages") or [])
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], dict) and messages[i].get("role") == "system":
            messages[i] = _with_last_block_marked(messages[i], convert_string=True)
            break
    # A breakpoint one block behind the end: Anthropic looks back from each breakpoint for the
    # longest prefix it holds, so the next turn, whose history extends this one, reads what this
    # turn wrote even though its own last block is new.
    last = messages[-1] if messages else None
    content = last.get("content") if isinstance(last, dict) else None
    if isinstance(last, dict) and isinstance(content, list) and len(content) >= 2 and isinstance(content[-2], dict):
        messages[-1] = {**last, "content": [*content[:-2], _marked(content[-2]), content[-1]]}
    elif len(messages) >= 2 and isinstance(messages[-2], dict):
        messages[-2] = _with_last_block_marked(messages[-2], convert_string=False)
    return {**body, "messages": messages, "cache_control": dict(_EPHEMERAL)}
