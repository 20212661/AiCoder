"""MCP tools → AiCoder tool system conversion.

Discovers tools from configured MCP servers and registers them as
namespaced builtin tools (``mcp__<server>__<tool>``):
  - ToolSpec carries the server's native JSON Schema (FC runners use it
    verbatim; CoT XML prompts get flattened ParamSpec entries)
  - McpToolHandler delegates execution to the server's tools/call
  - string params are coerced back to their schema types (the XML tool
    protocol only transports strings)
  - MCP tools are approval-gated: requires_approval defaults True and the
    permission layer's act-mode fallback is "ask"
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from ..tools.spec import ParamSpec, ToolSpec
from ..tools.handlers.base import ToolHandler
from ..tools.result import ToolCall, ToolResult

if TYPE_CHECKING:
    from .client import McpSessionManager
    from .config import McpServerConfig

MAX_TOOLS_PER_SERVER = 50


def mcp_tool_name(server: str, tool: str) -> str:
    return f"mcp__{server}__{tool}"


def _spec_for(server: str, tool_def: dict) -> ToolSpec:
    raw_name = str(tool_def.get("name", "")).strip()
    description = str(tool_def.get("description", "")).strip() or f"MCP tool {raw_name} on {server}"
    schema = tool_def.get("inputSchema") if isinstance(tool_def.get("inputSchema"), dict) else None

    params: list[ParamSpec] = []
    if schema:
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        for pname, pdef in props.items():
            if not isinstance(pdef, dict):
                continue
            ptype = pdef.get("type", "string")
            pdesc = str(pdef.get("description", "")) or f"({ptype})"
            params.append(ParamSpec(name=str(pname), required=pname in required, description=pdesc))

    instruction = f"MCP tool served by '{server}'."
    if schema and (schema.get("type") == "object") and schema.get("additionalProperties"):
        instruction += " Pass object/array params as JSON strings."

    return ToolSpec(
        name=mcp_tool_name(server, raw_name),
        description=description,
        parameters=params,
        instruction=instruction,
        raw_parameters_schema=schema,
    )


def _coerce_arguments(schema: dict | None, params: dict) -> dict:
    """Coerce string params back to their schema types (XML path)."""
    if not schema:
        return params
    props = schema.get("properties") or {}
    coerced: dict = {}
    for key, value in params.items():
        pdef = props.get(key) if isinstance(props.get(key), dict) else {}
        ptype = pdef.get("type")
        if isinstance(value, str) and ptype in ("object", "array", "number", "boolean"):
            try:
                coerced[key] = json.loads(value)
                continue
            except json.JSONDecodeError:
                pass  # leave as string; the server will report the mismatch
        coerced[key] = value
    return coerced


def _mcp_execute_impl(tool_call: ToolCall, coder) -> ToolResult:
    from .client import McpError

    tool_name = tool_call.name  # mcp__server__tool
    parts = tool_name.split("__", 2)
    if len(parts) != 3:
        return ToolResult.fail(tool_name, f"Malformed MCP tool name: {tool_name}")
    _, server, raw_tool = parts

    manager: McpSessionManager | None = getattr(coder, "_mcp_manager", None)
    client = manager.get(server) if manager is not None else None
    if client is None:
        return ToolResult.fail(tool_name, f"MCP server '{server}' is not connected")

    schema = None
    spec = coder.tool_registry.get(tool_name) if getattr(coder, "tool_registry", None) else None
    if spec is not None:
        schema = spec.raw_parameters_schema

    try:
        output = client.call_tool(raw_tool, _coerce_arguments(schema, dict(tool_call.params)))
        return ToolResult.ok(tool_name, output or "(no output)")
    except McpError as exc:
        return ToolResult.fail(tool_name, str(exc))
    except Exception as exc:  # server-side surprises must not crash the loop
        return ToolResult.fail(tool_name, f"MCP call error: {exc}")


def _mcp_description_impl(tool_call: ToolCall) -> str:
    return f"[mcp] {tool_call.name}"


class McpToolHandler(ToolHandler):
    """Handler bound to one MCP tool; name is set per instance."""

    requires_approval = True

    def __init__(self, tool_name: str):
        self.name = tool_name

    execute = staticmethod(_mcp_execute_impl)
    description = staticmethod(_mcp_description_impl)

    def validate_params(self, tool_call: ToolCall) -> str:
        return ""  # the server validates against its own schema


def discover_mcp_tools(
    root: str,
    manager: "McpSessionManager",
    configs: dict[str, "McpServerConfig"],
    warn=None,
) -> tuple[list[ToolSpec], list[ToolHandler]]:
    """Start configured servers and convert their tools.

    Failures are per-server isolated: a broken server yields a warning and
    zero tools, never an exception into session startup.
    """
    specs: list[ToolSpec] = []
    handlers: list[ToolHandler] = []

    for name, cfg in configs.items():
        if cfg.disabled:
            continue
        try:
            client = manager.start(cfg)
        except Exception as exc:
            if warn:
                warn(f"MCP server '{name}' failed to start: {str(exc)[:200]}")
            continue
        try:
            tools = client.list_tools()[:MAX_TOOLS_PER_SERVER]
        except Exception as exc:
            if warn:
                warn(f"MCP server '{name}' tool discovery failed: {str(exc)[:200]}")
            continue

        count = 0
        for tool_def in tools:
            if not isinstance(tool_def, dict) or not tool_def.get("name"):
                continue
            spec = _spec_for(name, tool_def)
            specs.append(spec)
            handlers.append(McpToolHandler(spec.name))
            count += 1
        if warn and count:
            warn(f"MCP server '{name}': {count} tool(s) available")

    return specs, handlers
