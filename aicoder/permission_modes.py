"""Mode-aware tool permission helpers — COMPATIBILITY SHIM.

The permission logic now lives in :mod:`aicoder.permission_service`
(``evaluate()`` — the single decision point consulted by both the LangGraph
``permission_node`` and the legacy ``ToolExecutor``).  This module keeps the
legacy ``can_use_tool_in_mode()`` surface for existing callers and tests,
delegating to the service and mapping the unified decision onto the old
``behavior`` triple.  New code should call ``permission_service.evaluate``
directly.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .mode_definitions import get_visible_tools
from .modes.config import FILE_EDIT_TOOLS, get_mode_config
from .permission_service import evaluate as _evaluate

# Re-exported for legacy importers (executor and tests import it from here).
__all__ = [
    "FILE_EDIT_TOOLS",
    "PLAN_MODE_VISIBLE_TOOLS",
    "PLAN_MODE_ALLOWED_TOOLS",
    "ACT_MODE_AUTO_APPROVED_COMMANDS",
    "ToolPermissionContext",
    "PermissionDecision",
    "get_visible_tool_specs",
    "can_use_tool_in_mode",
    "get_visible_tools",
]

PermissionMode = Literal["sniff", "plan", "act"]
PermissionBehavior = Literal["allow", "ask", "deny"]

# Re-export for backward compatibility
PLAN_MODE_VISIBLE_TOOLS = get_mode_config("plan").visible_tools
PLAN_MODE_ALLOWED_TOOLS = PLAN_MODE_VISIBLE_TOOLS
# Superseded by shell_policy (_ACT_ROUTINE_COMMANDS, LOW risk level).
ACT_MODE_AUTO_APPROVED_COMMANDS = frozenset({
    "mkdir",
    "touch",
})


@dataclass(frozen=True)
class ToolPermissionContext:
    mode: PermissionMode = "act"


@dataclass(frozen=True)
class PermissionDecision:
    """Legacy behavior-shaped decision (kept for older call sites)."""

    behavior: PermissionBehavior
    reason: str = ""


def get_visible_tool_specs(
    tools: list,
    mode: PermissionMode,
) -> list:
    """Filter tool specs to only those visible in the given mode."""
    from .modes.config import tool_visible_in_mode
    return [tool for tool in tools if tool_visible_in_mode(tool.name, mode)]


def can_use_tool_in_mode(
    tool_name: str,
    params: dict[str, str] | None,
    context: ToolPermissionContext,
    approval=None,
) -> PermissionDecision:
    """Legacy entry point — delegates to ``permission_service.evaluate``.

    Note: this shim cannot pass a workspace root (the legacy signature has
    none), so workspace-sensitive checks fall back to the CWD.  Call
    ``permission_service.evaluate(...)`` with ``root=`` for full fidelity.
    """
    decision = _evaluate(context.mode, tool_name, params, approval=approval)
    return PermissionDecision(behavior=decision.behavior, reason=decision.reason)
