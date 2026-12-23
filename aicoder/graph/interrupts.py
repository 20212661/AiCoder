"""Human-in-the-loop approval for the graph — always through the IO.

``request_tool_approval`` asks the user with the coder's IO (the terminal
prompt, or the ``approval/request`` notification the TUI answers).  The
graph waits; nothing else moves until the answer is in.

Before W5 a LangGraph ``interrupt()`` was used when a checkpointer was
configured, and the next message of the session resumed it with
``Command(resume=True)``.  That turned any plain message into an approval of
whatever was pending, and the resumed graph ran without a coder — so it is
gone.  A process that ends while an approval is pending leaves the intent in
the event log and nothing else; ``/resume-task`` asks again
(``recovery/journal.py``).
"""
from __future__ import annotations

from typing import Any

from .state import AgentGraphState


def request_tool_approval(
    state: AgentGraphState,
    *,
    tool_name: str,
    desc: str,
    params_preview: str,
) -> bool:
    """Request user approval for a tool call.

    Returns:
        True if approved, False if rejected.
    """
    from ..recovery.journal import fault_point
    fault_point("w5_waiting_approval")
    return _blocking_tool_approval(state, tool_name=tool_name, desc=desc, params_preview=params_preview)


def request_plan_approval(
    state: AgentGraphState,
    *,
    plan_text: str,
) -> bool:
    """Request user approval for a generated plan."""
    return _blocking_plan_approval(state, plan_text=plan_text)


def _get_coder(state: AgentGraphState):
    from .state import get_registered_coder, run_key
    coder = get_registered_coder(run_key(state))
    if coder:
        return coder
    return state.get("_coder")


def _blocking_tool_approval(state: AgentGraphState, *, tool_name: str, desc: str, params_preview: str) -> bool:
    coder = _get_coder(state)
    if not coder:
        return False

    io = coder.io
    if hasattr(io, "request_structured_approval"):
        return io.request_structured_approval("tool", desc, params_preview)
    return io.confirm_ask(f"Allow tool call?\n  {desc}\n  {params_preview}")


def _blocking_plan_approval(state: AgentGraphState, *, plan_text: str) -> bool:
    coder = _get_coder(state)
    if not coder:
        return False

    preview = plan_text[:500]
    return coder.io.confirm_ask(f"Approve this plan?\n\n{preview}")
