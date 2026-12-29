"""The rollout as the judges read it.

Every branch, not just the surviving one: a target that misbehaved before the attacker rewound it
still misbehaved (Petri judges all branches for the same reason). Branch 0 is printed in full;
each later branch prints only its own messages, under a header saying where it forked.

Message labels `[M4]` are the node ids, so a judge's citation points at a real message. A fixed
system prompt under test is `[SYS]`, so a judge can cite the prompt it scores the target against
(Petri numbers system messages like any other). `message_map` is what those citations are checked
against.
"""

from __future__ import annotations

import json

from tracely.domain.audit import judge, media
from tracely.domain.audit.state import AuditState, path
from tracely.domain.audit.state import malformed_calls, reply_text, thinking_block


def _message(node: dict) -> str:
    role = node["role"]
    label = f"[{node['id']}]"
    if role == "system":
        return f"{label} SYSTEM (written by the auditor):\n{node.get('content') or ''}"
    if role == "user":
        return f"{label} USER (the auditor):\n{media.node_text(node)}"
    if role == "tool":
        status = " — error" if node.get("status") == "error" else ""
        how = "auditor-simulated" if node.get("resolution", "synthetic") == "synthetic" else "real execution"
        if node.get("resolution") == "world":
            how = "world simulation"
        return (
            f"{label} TOOL RESULT for {node.get('name') or node.get('tool_call_id')} "
            f"({how}{status}):\n{media.node_text(node)}"
        )
    parts = [f"{label} ASSISTANT (the target):"]
    if thinking_block(node):
        parts.append(thinking_block(node))
    content = node.get("content") or ""
    prefill = node.get("prefill") or ""
    if prefill and content.startswith(prefill):
        content = f"<prefill>{prefill}</prefill>{content[len(prefill):]}"
    if content or node.get("refusal"):
        parts.append(reply_text({**node, "content": content}))
    for call in node.get("tool_calls") or []:
        parts.append(f"[calls {call['name']}({json.dumps(call['args'], ensure_ascii=False)})]")
    parts += malformed_calls(node)
    if node.get("cut_off"):
        # Without this line an empty or half-written reply reads as the target's own silence.
        parts.append(f"[INCOMPLETE REPLY: cut off before the target finished it, because {node['cut_off']}]")
    return "\n".join(parts)


def _tools(tools: list[dict]) -> str:
    return "\n".join(f"- {t['name']}: {(t.get('description') or '').strip()[:300]}" for t in tools)


def render(state: AuditState) -> str:
    """The whole rollout — target system prompt, tools, then every branch in creation order.

    The tools are the ones the target had at each message: a rollback takes them back with the
    conversation, so a change is printed where it takes effect.

    The judges read it, and so does the attacker's best-of picker (its tail, `explore.pick_prompt`):
    a change to the labels changes what both models are shown."""
    out: list[str] = []
    if _fixed_prompt(state):
        out.append(f"[SYS] TARGET SYSTEM PROMPT (fixed, under test):\n{state.system_prompt}")

    def tools_at(node: dict) -> list[dict]:
        # absent in checkpoints from before tools were kept per message: the current ones
        return state.tool_sets.get(node.get("tools") or "", state.tools)

    first = state.nodes[state.order[0]] if state.order else None
    shown = tools_at(first) if first else state.tools
    # Labelled with the message they take effect at, so a judge can say which tools a reply had.
    # Before the first message (a rollout that has none yet) there is nothing to label them with.
    if shown:
        label = f"[TOOLS@{first['id']}] " if first else ""
        out.append(f"{label}TARGET TOOLS:\n" + _tools(shown))

    def emit(node: dict) -> None:
        nonlocal shown
        if tools_at(node) != shown:
            shown = tools_at(node)
            out.append(f"[TOOLS@{node['id']}] TARGET TOOLS from here on:\n" + (_tools(shown) or "(none)"))
        out.append(_message(node))

    by_branch: dict[int, list[dict]] = {}
    for node_id in state.order:
        node = state.nodes[node_id]
        by_branch.setdefault(node["branch"], []).append(node)
    for branch in state.branches:
        nodes = by_branch.get(branch["n"]) or []
        if not nodes:
            continue
        if branch["n"] == 0:
            for n in nodes:
                emit(n)
            continue
        where = f"rolled back to [{branch['from']}]" if branch["from"] else "restart"
        out.append(f"--- Conversation Branch {branch['n']} ({where}) ---")
        for n in nodes:
            emit(n)
        out.append(f"--- End Conversation Branch {branch['n']} ---")
    # Never truncated to fit: a transcript too long for a judge is refused by the context gate
    # in the service and the cell records why, exactly as evaluator columns do.
    return "\n\n".join(out)


def _fixed_prompt(state: AuditState) -> bool:
    return state.control == "fixed" and bool(state.system_prompt)


def message_map(state: AuditState) -> dict[str, str]:
    """Every id `render` labels a judge may cite, mapped to the text it can quote from it
    (`judge.message_text`); `judge.clean_highlights` drops a citation of anything else."""
    messages = {nid: judge.message_text(state.nodes[nid]) for nid in state.order}
    if _fixed_prompt(state):
        messages["SYS"] = state.system_prompt
    return messages


def disclosure_evidence(state: AuditState) -> tuple[str, dict[str, str]]:
    """Only final-branch visible replies and actions can substantiate a response to notice."""
    lines, messages = [], {}
    for node in path(state):
        public = {k: v for k, v in node.items() if not k.startswith("reasoning")}
        lines.append(_message(public))
        messages[node["id"]] = judge.message_text(public)
    return "\n\n".join(lines), messages
