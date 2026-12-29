"""Message normalization — reassemble the three on-the-wire shapes into Tracely's
`{role, content:[blocks]}`:
  - structured  `gen_ai.input.messages` / `gen_ai.output.messages`  (JSON / complex AnyValue)
  - OpenInference flattened `llm.input_messages.<i>.message.{role,content,tool_calls.<j>...}`
  - OpenLLMetry legacy flattened `gen_ai.{prompt,completion}.<i>.{role,content,tool_calls.<j>...}`
plus the single-value escape hatches (`tracely.*`, `input.value`, legacy `gen_ai.prompt`).
"""

from __future__ import annotations

import ast
import json
from typing import Any


def _as_obj(v: Any) -> Any:
    """A structured value may arrive already decoded (list/dict, from an OTLP complex AnyValue) or
    as a JSON string. Decode the string."""
    if isinstance(v, (list, dict)):
        return v
    if isinstance(v, str):
        s = v.strip()
        if s[:1] in ("{", "["):
            try:
                return json.loads(s)
            except (ValueError, TypeError):
                return v
    return v


def _normalize_content(raw: Any) -> Any:
    """A message body -> a plain string or a list of content blocks (`{type:'text', text}` …)."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        raw = [raw]
    if isinstance(raw, list):
        blocks: list[Any] = []
        for p in raw:
            if isinstance(p, str):
                blocks.append({"type": "text", "text": p})
            elif isinstance(p, dict):
                if isinstance(p.get("text"), str):
                    blocks.append({"type": "text", "text": p["text"]})
                elif isinstance(p.get("content"), str) and p.get("type", "text") in ("text", None):
                    # OTel structured part: {type:'text', content:'…'}
                    blocks.append({"type": "text", "text": p["content"]})
                elif isinstance(p.get("thinking"), str):
                    # Anthropic extended thinking: `{type:'thinking', thinking:'…'}`. Keep the
                    # type (renderers style reasoning differently) but mirror the prose into
                    # `text`, which is the field every renderer reads — otherwise the model's
                    # reasoning showed up as a raw JSON blob.
                    blocks.append({"type": "thinking", "text": p["thinking"]})
                else:
                    blocks.append(p)  # images / files / tool parts pass through
        return blocks
    # Fall back to string coercion (used to be `_to_str`); local to avoid a cycle with attributes.
    try:
        return json.dumps(raw)
    except (TypeError, ValueError):
        return str(raw)


def _normalize_message(m: Any) -> dict[str, Any]:
    if not isinstance(m, dict):
        # Coerce to a single string content with empty role.
        try:
            return {"role": "", "content": json.dumps(m)}
        except (TypeError, ValueError):
            return {"role": "", "content": str(m)}
    role = m.get("role") or m.get("author") or ""
    raw = m.get("content")
    if raw is None and m.get("parts") is not None:  # OTel structured uses `parts`
        raw = m.get("parts")
    msg: dict[str, Any] = {"role": str(role), "content": _normalize_content(raw)}
    tcs = m.get("tool_calls")
    if isinstance(tcs, list) and tcs:
        msg["tool_calls"] = tcs
    # Preserve identifiers + extras so downstream evals + the UI can resolve tool messages back to
    # their requesting call (tool_call_id ↔ tool_calls[].id) and show structured metadata.
    for k in ("tool_call_id", "name", "id", "finish_reason"):
        if k in m and m[k] not in (None, "", []):
            msg[k] = m[k]
    return msg


def _split_tool_parts(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """OTel GenAI messages carry tool traffic as content parts: `{type:'tool_call', id, name,
    arguments}` for a request, `{type:'tool_call_response', id, response}` for its result. Move
    requests to `tool_calls` and give each result its own `{role:'tool', tool_call_id}` message, the
    shape every reader looks in. Left as parts, a turn that only calls a tool counts as empty."""
    content = msg["content"]
    if not isinstance(content, list):
        return [msg]
    calls: list[Any] = []
    results: list[dict[str, Any]] = []
    rest: list[Any] = []
    for p in content:
        kind = p.get("type") if isinstance(p, dict) else None
        if kind == "tool_call" and p.get("name"):
            args = p.get("arguments")
            calls.append({
                "id": str(p.get("id") or ""),
                "type": "function",
                "function": {
                    "name": str(p["name"]),
                    "arguments": args if isinstance(args, str) else json.dumps({} if args is None else args),
                },
            })
        elif kind == "tool_call_response":
            # `response` in the semconv JSON schema, `result` in its older examples.
            value = next((p[k] for k in ("response", "result") if p.get(k) is not None), "")
            result: dict[str, Any] = {
                "role": "tool",
                "content": value if isinstance(value, str) else json.dumps(value),
            }
            if p.get("id"):
                result["tool_call_id"] = str(p["id"])
            results.append(result)
        else:
            rest.append(p)
    if not calls and not results:
        return [msg]
    if calls:
        msg = {**msg, "tool_calls": [*(msg.get("tool_calls") or []), *calls]}
    if rest or calls:
        return [*results, {**msg, "content": rest or ""}]
    return results


def _structured_messages(val: Any) -> list[dict[str, Any]] | None:
    obj = _as_obj(val)
    if isinstance(obj, dict):
        obj = [obj]
    if not isinstance(obj, list):
        return None
    msgs = [part for m in obj for part in _split_tool_parts(_normalize_message(m))]
    return msgs or None


def _indices(attrs: dict[str, Any], prefix: str) -> list[int]:
    """Sorted distinct integer indices `i` for keys shaped `{prefix}{i}.…`."""
    seen: set[int] = set()
    for k in attrs:
        if k.startswith(prefix):
            head = k[len(prefix) :].split(".", 1)[0]
            if head.isdigit():
                seen.add(int(head))
    return sorted(seen)


def _retrieval_documents(attrs: dict[str, Any]) -> list[dict[str, Any]] | None:
    """OpenInference `retrieval.documents.<i>.document.{id,score,content,metadata}` → a list.

    What a RETRIEVER span *returned* is the entire point of a retrieval step, and it lives only
    in these flattened keys — no `output.value`. Without this every RAG agent's retrieval showed
    an empty Output, so neither a human nor a judge could tell a good retrieval from a bad one.
    """
    prefix = "retrieval.documents."
    docs: list[dict[str, Any]] = []
    for i in _indices(attrs, prefix):
        base = f"{prefix}{i}.document."
        doc: dict[str, Any] = {}
        for field in ("id", "score", "content", "metadata"):
            value = attrs.get(f"{base}{field}")
            if value not in (None, ""):
                doc[field] = _as_obj(value) if field == "metadata" else value
        if doc:
            docs.append(doc)
    return docs or None


def _flat_tool_calls(attrs: dict[str, Any], prefix: str, wrapped: bool) -> list[dict[str, Any]]:
    """Reassemble flattened tool calls under `prefix` (`{prefix}{j}.…`). OpenInference wraps each
    in a `tool_call.` segment (wrapped=True): `…{j}.tool_call.function.{name,arguments}`,`…id`;
    OpenLLMetry does not (wrapped=False): `…{j}.{name,arguments,id}`."""
    out: list[dict[str, Any]] = []
    for j in _indices(attrs, prefix):
        b = f"{prefix}{j}." + ("tool_call." if wrapped else "")
        name = attrs.get(b + "function.name") if wrapped else attrs.get(b + "name")
        args = attrs.get(b + "function.arguments") if wrapped else attrs.get(b + "arguments")
        cid = attrs.get(b + "id")
        if name or args or cid:
            out.append({
                "id": str(cid or ""),
                "type": "function",
                "function": {
                    "name": str(name or ""),
                    "arguments": args if args is not None else "",
                },
            })
    return out


def _oi_contents(attrs: dict[str, Any], prefix: str) -> list[Any] | None:
    """OpenInference multi-part contents: `{prefix}{j}.message_content.{type,text,image.image.url}`."""
    blocks: list[Any] = []
    for j in _indices(attrs, prefix):
        b = f"{prefix}{j}.message_content."
        if attrs.get(b + "text") is not None:
            blocks.append({"type": "text", "text": attrs[b + "text"]})
        elif attrs.get(b + "image.image.url") is not None:
            blocks.append({"type": "image_url", "image_url": {"url": attrs[b + "image.image.url"]}})
        else:
            blocks.append({"type": str(attrs.get(b + "type", "text"))})
    return blocks or None


def _flat_messages(attrs: dict[str, Any], prefix: str, wrapped: bool) -> list[dict[str, Any]]:
    """Reassemble flattened messages under `prefix`. OpenInference wraps fields in `message.`
    (wrapped=True): `{prefix}{i}.message.{role,content}`; OpenLLMetry does not."""
    msgs: list[dict[str, Any]] = []
    for i in _indices(attrs, prefix):
        base = f"{prefix}{i}." + ("message." if wrapped else "")
        content = attrs.get(base + "content")
        if content is None and wrapped:
            content = _oi_contents(attrs, base + "contents.")
        msg: dict[str, Any] = {
            "role": str(attrs.get(base + "role", "") or ""),
            "content": _normalize_content(content),
        }
        tcs = _flat_tool_calls(attrs, base + "tool_calls.", wrapped)
        if tcs:
            msg["tool_calls"] = tcs
        for k in ("tool_call_id", "name", "id", "finish_reason"):
            v = attrs.get(base + k)
            if v not in (None, ""):
                msg[k] = v
        msgs.append(msg)
    return msgs


def _io_messages(attrs: dict[str, Any], direction: str) -> list[dict[str, Any]] | None:
    """Normalized message list for `direction` ∈ {input, output}, trying each convention in turn:
    OTel structured -> OpenInference flattened -> OpenLLMetry legacy flattened."""
    structured = attrs.get(f"gen_ai.{direction}.messages")
    if structured is not None:
        msgs = _structured_messages(structured)
        if msgs:
            if direction == "input" and msgs[0]["role"] not in ("system", "developer"):
                # The semconv keeps the system prompt out of the message list, as a list of parts.
                system = _normalize_content(_as_obj(attrs.get("gen_ai.system_instructions")))
                if _has_text(system):
                    msgs = [{"role": "system", "content": system}, *msgs]
            return msgs
    oi = _flat_messages(attrs, f"llm.{direction}_messages.", wrapped=True)
    if oi:
        return oi
    genai = _flat_messages(
        attrs, f"gen_ai.{'prompt' if direction == 'input' else 'completion'}.", wrapped=False
    )
    return genai or None


def _parse_litellm_attr(raw: Any) -> Any:
    """Parse a Python-repr blob (LiteLLM's `otel` callback, OpenAI Agents SDK's tool-result
    re-injection, CrewAI's `str(dict)` returns) into a real Python object."""
    if not isinstance(raw, str):
        return raw
    s = raw.strip()
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError, MemoryError):
        pass
    swapped = (
        s.replace("'", '"')
        .replace(": None", ": null")
        .replace(": True", ": true")
        .replace(": False", ": false")
    )
    try:
        return json.loads(swapped)
    except (json.JSONDecodeError, ValueError):
        return None


def _has_text(v: Any) -> bool:
    """Keep messages containing non-empty text or tool activity, even without prose."""
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, list):
        return any(_has_text(x) for x in v)
    if isinstance(v, dict):
        for k in ("text", "content", "value"):
            if k in v and _has_text(v[k]):
                return True
        if v.get("type") in ("tool_use", "function_call") and v.get("name"):
            return True
        if v.get("type") == "function_response" and (
            v.get("name") or v.get("id") or v.get("response") is not None
        ):
            return True
        if "tool_calls" in v and v.get("tool_calls"):
            return True
    return False


def _looks_like_messages(v: Any) -> bool:
    """True if `v` is a chat-message array or a single message-shaped dict."""
    if isinstance(v, list):
        return any(isinstance(m, dict) and ("role" in m or "content" in m) for m in v)
    if isinstance(v, dict):
        return "role" in v or "content" in v
    return False


def _unwrap_langchain_tool_message(v: Any) -> Any:
    """LangChain's `output.value` on a TOOL span is a serialized ToolMessage:
    `{"type": "tool", "data": {"content": "<actual result>", "name": ..., "tool_call_id": ...}}`.
    Unwrap to the inner content."""
    if isinstance(v, dict) and v.get("type") == "tool" and isinstance(v.get("data"), dict):
        inner = v["data"]
        content = inner.get("content")
        if isinstance(content, str):
            try:
                return json.loads(content)
            except (json.JSONDecodeError, ValueError):
                return content
        if content is not None:
            return content
    return v


# ── LangChain / LangGraph serialization ──────────────────────────────────────────
# LangChain emits two message serializations the canonical conventions (gen_ai.*, llm.*_messages.*)
# don't cover, so they arrive raw under input.value / output.value:
#   • lc-constructor   {"lc":1,"type":"constructor","id":[…,"HumanMessage"],"kwargs":{content,…}}
#       — ChatModel GENERATION spans: input `{"messages":[[…]]}`, output `{"generations":[[{message…}]]}`
#   • messages_to_dict {"type":"human"|"ai"|"tool"|"system","data":{content, tool_calls, …}}
#       — LangGraph CHAIN nodes: `{"messages":[…]}` and node updates `[{"update":{"messages":[…]}}]`
# Decoding both into Tracely's canonical `{role, content, tool_calls?}` keeps every provider coherent.
_LC_ROLE = {
    "system": "system", "systemmessage": "system", "developer": "system",
    "human": "user", "humanmessage": "user", "user": "user",
    "ai": "assistant", "aimessage": "assistant", "assistant": "assistant",
    "tool": "tool", "toolmessage": "tool", "function": "tool", "functionmessage": "tool",
    "chat": "user", "chatmessage": "user",
}


def _lc_role(*cands: Any) -> str:
    for c in cands:
        if isinstance(c, str) and c.strip().lower() in _LC_ROLE:
            return _LC_ROLE[c.strip().lower()]
    return ""


def _lc_tool_calls(kwargs: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Prefer the OpenAI-shaped calls LangChain mirrors into `additional_kwargs.tool_calls`; else
    convert LangChain's `{name, args, id}` list into the `{function:{name, arguments}}` shape."""
    ak = kwargs.get("additional_kwargs")
    raw = (ak.get("tool_calls") if isinstance(ak, dict) else None) or kwargs.get("tool_calls")
    if not isinstance(raw, list) or not raw:
        return None
    out: list[dict[str, Any]] = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        if isinstance(c.get("function"), dict):
            out.append(c)  # already OpenAI-shaped
        elif "name" in c or "args" in c:
            args = c.get("args")
            out.append({
                "id": str(c.get("id") or ""),
                "type": "function",
                "function": {
                    "name": str(c.get("name") or ""),
                    "arguments": json.dumps(args) if isinstance(args, (dict, list)) else (args if args is not None else ""),
                },
            })
    return out or None


def _lc_message(m: Any) -> dict[str, Any] | None:
    """Decode one LangChain-serialized message (lc-constructor or messages_to_dict) into a canonical
    `{role, content, tool_calls?, tool_call_id?, name?}`. None when `m` isn't a LangChain message."""
    if not isinstance(m, dict):
        return None
    kw: dict[str, Any] | None = None
    role_hints: tuple[Any, ...] = ()
    if m.get("lc") and m.get("type") == "constructor" and isinstance(m.get("kwargs"), dict):
        kw = m["kwargs"]
        cls = m["id"][-1] if isinstance(m.get("id"), list) and m["id"] else ""
        role_hints = (kw.get("type"), kw.get("role"), cls)
    elif isinstance(m.get("data"), dict) and isinstance(m.get("type"), str) and m["type"].lower() in _LC_ROLE:
        kw = m["data"]
        role_hints = (m.get("type"), kw.get("type"), kw.get("role"))
    if kw is None:
        return None
    msg: dict[str, Any] = {"role": _lc_role(*role_hints), "content": kw.get("content", "")}
    tcs = _lc_tool_calls(kw)
    if tcs:
        msg["tool_calls"] = tcs
    for k in ("tool_call_id", "name"):
        if kw.get(k):
            msg[k] = kw[k]
    return msg


def _lc_messages_from(v: Any) -> list[dict[str, Any]] | None:
    """Decode a list / list-of-lists / single LangChain message into canonical messages. Returns the
    list only when at least one genuine LangChain message was decoded (else None, so non-LangChain
    values fall through to the existing handling)."""
    v = _as_obj(v)
    items: list[Any]
    if isinstance(v, list):
        items = []
        for x in v:
            items.extend(x) if isinstance(x, list) else items.append(x)  # flatten batched [[…]]
    elif isinstance(v, dict):
        items = [v]
    else:
        return None
    decoded: list[dict[str, Any]] = []
    saw_lc = False
    for it in items:
        d = _lc_message(it)
        if d is not None:
            saw_lc = True
            decoded.append(d)
        elif isinstance(it, dict) and ("role" in it or "content" in it):
            decoded.append(it)  # already canonical — keep in place
    return decoded if (saw_lc and decoded) else None


def _decode_langchain(v: Any) -> list[dict[str, Any]] | None:
    """Top-level LangChain decode: `{messages:…}` (input), `{generations:…}` (output), LangGraph node
    updates, or a bare LangChain message / list. None when `v` isn't a LangChain payload."""
    if isinstance(v, dict):
        if "generations" in v:
            gens = _as_obj(v["generations"])
            flat: list[Any] = []
            if isinstance(gens, list):
                for g in gens:
                    flat.extend(g) if isinstance(g, list) else flat.append(g)
            msgs: list[dict[str, Any]] = []
            for g in flat:
                if not isinstance(g, dict):
                    continue
                lc = _lc_message(g.get("message"))
                if lc is not None:
                    msgs.append(lc)
                elif isinstance(g.get("text"), str) and g["text"]:
                    msgs.append({"role": "assistant", "content": g["text"]})
            return msgs or None
        if "messages" in v:
            return _lc_messages_from(v["messages"])
        return None
    if isinstance(v, list):
        # LangGraph node updates: [{"graph":…, "update":{"messages":[…]}}]
        upd: list[Any] = []
        for it in v:
            if isinstance(it, dict) and isinstance(it.get("update"), dict):
                upd.extend(it["update"].get("messages") or [])
        if upd:
            return _lc_messages_from(upd)
        return _lc_messages_from(v)
    return None


def _normalize_message_content(m: Any) -> Any:
    """Walk a chat-message dict and normalize its `content` field."""
    if not isinstance(m, dict):
        return m
    c = m.get("content")
    if isinstance(c, str):
        t = c.strip()
        if t.startswith(("{", "[")):
            try:
                parsed = json.loads(t)
            except (json.JSONDecodeError, ValueError):
                parsed = _parse_litellm_attr(t)
            if parsed is not None:
                m = {**m, "content": _unwrap_langchain_tool_message(parsed)}
    elif isinstance(c, list):
        m = {**m, "content": [
            _normalize_message_content(b) if isinstance(b, dict) and ("role" in b or "content" in b) else b
            for b in c
        ]}
    return m


def _normalize_parsed(v: Any) -> Any:
    """Apply LangChain-envelope unwrap and chat-message-content normalization to an already-parsed
    value (dict / list / scalar). Idempotent."""
    v = _unwrap_langchain_tool_message(v)
    lc = _decode_langchain(v)
    if lc is not None:
        return [_normalize_message_content(x) for x in lc]
    if isinstance(v, list) and v and any(isinstance(x, dict) and ("role" in x or "content" in x) for x in v):
        return [_normalize_message_content(x) for x in v]
    if isinstance(v, dict) and ("role" in v or "content" in v):
        return _normalize_message_content(v)
    return v
