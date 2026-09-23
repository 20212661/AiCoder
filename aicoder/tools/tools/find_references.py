"""find_references 工具定义 — 查找符号的引用/使用位置"""
from ..spec import ToolSpec, ParamSpec

FIND_REFERENCES_SPEC = ToolSpec(
    name="find_references",
    description=(
        "Find where a symbol is USED (referenced) across the repository, excluding "
        "its definition. Use before renaming or changing a signature to see all "
        "call sites that may need updating."
    ),
    parameters=[
        ParamSpec(
            name="name",
            required=True,
            description="Symbol name to find references for",
        ),
        ParamSpec(
            name="substring",
            required=False,
            description="Set to 'true' to match symbols containing the name (default: exact)",
        ),
    ],
    instruction=(
        "Combine with find_symbol: locate the definition first, then enumerate "
        "its references to understand blast radius before editing."
    ),
)
