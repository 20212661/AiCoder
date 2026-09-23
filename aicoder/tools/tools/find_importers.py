"""find_importers 工具定义 — 查找导入某模块的文件（影响面分析）"""
from ..spec import ToolSpec, ParamSpec

FIND_IMPORTERS_SPEC = ToolSpec(
    name="find_importers",
    description=(
        "List files that import the given dotted module (e.g. 'aicoder.plan'). "
        "Use before changing a module's public surface to see the blast radius."
    ),
    parameters=[
        ParamSpec(
            name="module",
            required=True,
            description="Dotted module path, e.g. 'pkg.sub.mod'",
        ),
    ],
)
