"""LangGraph agents (create_agent + OpenAI) for failure intelligence.

- analyze_cluster: read a cluster's traces -> semantic title/description/severity/fix + per-trace summaries.

Heavy imports are lazy so the worker/API start even without the LLM stack exercised.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from tracely.config import settings


class TraceSummary(BaseModel):
    trace_id: str
    summary: str = Field(description="one short sentence: what went wrong in THIS specific trace")


class ClusterAnalysis(BaseModel):
    title: str = Field(description="short, specific, human-readable issue title")
    description: str = Field(description="2-4 sentences explaining the shared root-cause failure mode")
    severity: str = Field(description="one of: low, medium, high")
    taxonomy: str = Field(description="short category, e.g. 'tool execution', 'prompt conflict', 'hallucination'")
    proposed_fix: str = Field(description="a concrete, actionable suggested fix")
    trace_summaries: list[TraceSummary] = Field(default_factory=list)


class IssueGroup(BaseModel):
    title: str = Field(description="final issue title")
    description: str = Field(description="final issue description")
    member_cluster_indices: list[int] = Field(description="indices of the input clusters that are the SAME issue")


def _ask(msg: str, response_format):
    # Through `run_structured_agent`, like every structured call: its guard stops a reply that
    # carries no answer instead of asking again up to LangGraph's 10,007-step recursion limit.
    from tracely.infrastructure.llm.provider import run_structured_agent

    return run_structured_agent(msg, response_format=response_format, model=settings.agent_model)


def analyze_cluster(traces_text: str) -> ClusterAnalysis:
    msg = (
        "You are a senior AI engineer triaging agent failures. The traces below were grouped "
        "together by an embedding clusterer. Identify the SHARED root-cause failure mode, then "
        "produce:\n"
        "- title: short and specific, naming the concrete failure MECHANISM (e.g. 'get_weather "
        "errors with upstream timeout' or 'get_weather requested but never executed'). Never use "
        "vague words like 'issues' or 'problems'.\n"
        "- description: 2-4 sentences stating ONLY what the trace evidence shows. Do not invent "
        "causes, error types, or 'timeouts' that are not present in the text.\n"
        "- severity: low | medium | high.\n"
        "- taxonomy: a short MECHANISM category, e.g. 'tool error', 'tool not executed', "
        "'hallucinated answer', 'wrong output'.\n"
        "- proposed_fix: one concrete fix that matches the actual mechanism.\n"
        "- trace_summaries: one short factual sentence per trace.\n\n" + traces_text
    )
    return _ask(msg, ClusterAnalysis)
