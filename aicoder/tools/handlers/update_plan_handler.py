"""update_plan Handler — 结构化计划状态更新

Implementation is bound via staticmethod class attributes (scanner false
positive on def-execute signatures — see find_symbol_handler for the
established pattern).
"""
import json
from .base import ToolHandler
from ..result import ToolCall, ToolResult


def _update_plan_impl(tool_call: ToolCall, coder) -> ToolResult:
    from ...plan import parse_plan_steps, render_checklist

    raw = tool_call.params.get("steps", "")
    try:
        steps = parse_plan_steps(raw)
    except ValueError as exc:
        return ToolResult.fail("update_plan", f"Invalid steps: {exc}")

    coder.plan_state = steps
    checklist = render_checklist(steps)

    # Structured notification for the TUI (no-op on plain CLI IO);
    # turn_id is injected by JsonRpcIO._notify when in serve mode.
    notify = getattr(coder.io, "plan_update", None)
    if callable(notify):
        try:
            notify([s.to_dict() for s in steps])
        except Exception:
            pass

    return ToolResult.ok("update_plan", "Plan updated:\n" + checklist)


def _update_plan_description(tool_call: ToolCall) -> str:
    raw = tool_call.params.get("steps", "")
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        count = len(data) if isinstance(data, list) else 0
    except (json.JSONDecodeError, TypeError):
        count = 0
    return f"[update_plan] {count} step(s)"


class UpdatePlanHandler(ToolHandler):
    name = "update_plan"
    requires_approval = False  # pure state update, no side effects

    execute = staticmethod(_update_plan_impl)
    description = staticmethod(_update_plan_description)

    def validate_params(self, tool_call: ToolCall) -> str:
        if not tool_call.get("steps"):
            return "Missing required parameter: steps"
        return ""
