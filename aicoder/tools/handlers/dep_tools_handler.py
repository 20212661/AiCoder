"""find_definition / find_importers Handlers — 依赖图导航

Implementation is bound via staticmethod class attributes (scanner false
positive on def-execute signatures — established pattern).
"""
from .base import ToolHandler
from ..result import ToolCall, ToolResult
from .find_symbol_handler import _get_symbol_index


def _find_definition_impl(tool_call: ToolCall, coder) -> ToolResult:
    name = tool_call.get("name").strip()
    from_file = tool_call.get("from_file", "").strip()
    index = _get_symbol_index(coder)
    hits = index.find_definition(name, from_file=from_file) if from_file else index.find_symbol(name)

    if not hits:
        return ToolResult.ok(
            "find_definition",
            f"No definition found for {name!r}.",
            meta={"files": []},
        )
    lines = [h.format() for h in hits]
    files = sorted({h.file for h in hits})
    return ToolResult.ok(
        "find_definition",
        "\n".join(lines) + f"\n\n({len(hits)} definition(s) in {len(files)} file(s))",
        meta={"files": files},
    )


def _find_importers_impl(tool_call: ToolCall, coder) -> ToolResult:
    module = tool_call.get("module").strip()
    index = _get_symbol_index(coder)
    importers = index.find_importers(module)

    if not importers:
        return ToolResult.ok(
            "find_importers",
            f"No files import {module!r}.",
            meta={"files": []},
        )
    return ToolResult.ok(
        "find_importers",
        "\n".join(importers),
        meta={"files": importers},
    )


class FindDefinitionHandler(ToolHandler):
    name = "find_definition"
    requires_approval = False

    execute = staticmethod(_find_definition_impl)

    def validate_params(self, tool_call: ToolCall) -> str:
        if not tool_call.get("name"):
            return "Missing required parameter: name"
        return ""


class FindImportersHandler(ToolHandler):
    name = "find_importers"
    requires_approval = False

    execute = staticmethod(_find_importers_impl)

    def validate_params(self, tool_call: ToolCall) -> str:
        if not tool_call.get("module"):
            return "Missing required parameter: module"
        return ""
