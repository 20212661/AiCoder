"""find_definition 工具定义 — 通过 import 链解析符号定义位置"""
from ..spec import ToolSpec, ParamSpec

FIND_DEFINITION_SPEC = ToolSpec(
    name="find_definition",
    description=(
        "Resolve where a symbol is DEFINED, walking the import chain. Given the "
        "file you are looking from, follows its 'from X import name' statements "
        "to the defining module and returns exact file:line locations. "
        "Falls back to a whole-repo definition search."
    ),
    parameters=[
        ParamSpec(name="name", required=True, description="Symbol name to resolve"),
        ParamSpec(
            name="from_file",
            required=False,
            description="Repo-relative path of the file referencing the symbol "
            "(enables import-chain resolution)",
        ),
    ],
    instruction="Prefer over find_symbol when you know the referencing file.",
)
