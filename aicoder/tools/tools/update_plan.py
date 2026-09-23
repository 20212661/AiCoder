"""update_plan 工具定义 — 结构化计划状态更新（整体替换语义）"""
from ..spec import ToolSpec, ParamSpec

UPDATE_PLAN_SPEC = ToolSpec(
    name="update_plan",
    description=(
        "Maintain a structured task plan as a live checklist. Each call REPLACES "
        "the whole list — send the complete current step array every time. "
        "Mark steps pending/running/completed/failed as work progresses. "
        "Use this at the start of multi-step work and update it whenever a "
        "step's status changes."
    ),
    parameters=[
        ParamSpec(
            name="steps",
            required=True,
            description=(
                'JSON array like [{"description": "read config", "status": "completed"}, '
                '{"description": "fix bug", "status": "running"}]. status: '
                "pending|running|completed|failed"
            ),
        ),
    ],
    instruction=(
        "Call update_plan before starting multi-step work, then after each "
        "step completes. One call replaces the entire checklist."
    ),
)
