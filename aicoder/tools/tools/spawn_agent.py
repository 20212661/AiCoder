"""spawn_agent 工具定义 — 并行只读子任务"""
from ..spec import ToolSpec, ParamSpec

SPAWN_AGENT_SPEC = ToolSpec(
    name="spawn_agent",
    description=(
        "Run 1-5 parallel READ-ONLY subagent tasks, each with fresh context. "
        "Use for independent investigation slices (e.g. 'audit auth flow', "
        "'map test coverage for pkg/x'). Each subagent answers its task and "
        "reports token/tool stats; answers come back as the tool result. "
        "Subagents cannot edit files (sniff/plan modes only)."
    ),
    parameters=[
        ParamSpec(
            name="tasks",
            required=True,
            description=(
                'JSON array like [{"task": "audit X", "mode": "sniff"}, ...] '
                "(mode: sniff|plan, default sniff; max 5 tasks)"
            ),
        ),
    ],
    instruction=(
        "Use for parallelizable research, not for sequential work. Tasks "
        "must be self-contained — subagents share no conversation state."
    ),
)
