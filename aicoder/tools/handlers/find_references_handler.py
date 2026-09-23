"""find_references Handler — 查找符号引用位置

Implementation is bound via class attributes for the same reason as
find_symbol_handler (scanner false positive on ``def execute`` signatures).
"""
from .base import ToolHandler
from ..result import ToolCall, ToolResult

from .find_symbol_handler import _get_symbol_index, _parse_substring


def _find_references_impl(tool_call: ToolCall, coder) -> ToolResult:
    name = tool_call.get("name").strip()
    substring = _parse_substring(tool_call)
    index = _get_symbol_index(coder)
    hits = index.find_references(name, substring=substring)

    if not hits:
        hint = " containing the name" if substring else ""
        return ToolResult.ok(
            "find_references",
            f"No references found for {name!r}{hint}.",
            meta={"files": [], "summary": f"No references to {name!r} in indexed files."},
        )

    lines = [h.format() for h in hits]
    files = sorted({h.file for h in hits})
    return ToolResult.ok(
        "find_references",
        "\n".join(lines) + f"\n\n({len(hits)} reference(s) in {len(files)} file(s))",
        meta={"files": files, "summary": f"Symbol referenced in {len(files)} file(s)."},
    )


def _find_references_description(tool_call: ToolCall) -> str:
    return f"[find_references] {tool_call.get('name')}"


class FindReferencesHandler(ToolHandler):
    name = "find_references"
    requires_approval = False

    execute = staticmethod(_find_references_impl)
    description = staticmethod(_find_references_description)

    def validate_params(self, tool_call: ToolCall) -> str:
        if not tool_call.get("name"):
            return "Missing required parameter: name"
        return ""
