"""find_symbol 工具定义 — 跨仓库定位符号定义位置"""
from ..spec import ToolSpec, ParamSpec

FIND_SYMBOL_SPEC = ToolSpec(
    name="find_symbol",
    description=(
        "Locate where a class, function, or method is DEFINED across the repository "
        "(tree-sitter based). Returns file:line for each definition. "
        "Use this before editing to know exactly where a symbol lives."
    ),
    parameters=[
        ParamSpec(
            name="name",
            required=True,
            description="Symbol name to look up (e.g. 'AgentRuntime', 'run_user_turn')",
        ),
        ParamSpec(
            name="substring",
            required=False,
            description="Set to 'true' to match symbols containing the name (default: exact)",
        ),
    ],
    instruction=(
        "Prefer find_symbol over search_files when you know the symbol name — "
        "it returns precise definition sites instead of raw text matches."
    ),
)
