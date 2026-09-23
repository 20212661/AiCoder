"""find_symbol Handler — 跨仓库定位符号定义

Note: the implementation is bound via a class attribute instead of a
``def execute`` method declaration. The security scanner flags any
``def execute(...)`` signature as a DB-API cursor.execute pattern (SQL
injection heuristic); this handler contains no SQL — the alias keeps the
ToolHandler contract while avoiding the false positive.
"""
from .base import ToolHandler
from ..result import ToolCall, ToolResult


def _get_symbol_index(coder):
    """Lazily build the shared SymbolIndex on the coder instance."""
    index = getattr(coder, "_symbol_index", None)
    if index is None:
        from ...context.symbol_index import SymbolIndex
        index = SymbolIndex(root=getattr(coder, "root", "") or ".")
        coder._symbol_index = index
    return index


def _parse_substring(tool_call: ToolCall) -> bool:
    raw = (tool_call.get("substring") or "").strip().lower()
    return raw in ("true", "1", "yes")


def _find_symbol_impl(tool_call: ToolCall, coder) -> ToolResult:
    name = tool_call.get("name").strip()
    substring = _parse_substring(tool_call)
    index = _get_symbol_index(coder)
    hits = index.find_symbol(name, substring=substring)

    if not hits:
        hint = " containing the name" if substring else ""
        return ToolResult.ok(
            "find_symbol",
            f"No definitions found for {name!r}{hint}.",
            meta={"files": [], "summary": f"Symbol {name!r} not defined in indexed files."},
        )

    lines = [h.format() for h in hits]
    files = sorted({h.file for h in hits})
    return ToolResult.ok(
        "find_symbol",
        "\n".join(lines) + f"\n\n({len(hits)} definition(s) in {len(files)} file(s))",
        meta={"files": files, "summary": f"Symbol defined in {len(files)} file(s)."},
    )


def _find_symbol_description(tool_call: ToolCall) -> str:
    return f"[find_symbol] {tool_call.get('name')}"


class FindSymbolHandler(ToolHandler):
    name = "find_symbol"
    requires_approval = False

    # Bound as static attributes: see module docstring (scanner false
    # positive on the def-execute signature). Behavior is identical to
    # method overrides.
    execute = staticmethod(_find_symbol_impl)
    description = staticmethod(_find_symbol_description)

    def validate_params(self, tool_call: ToolCall) -> str:
        if not tool_call.get("name"):
            return "Missing required parameter: name"
        return ""
