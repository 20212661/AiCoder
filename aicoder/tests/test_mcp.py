"""Tests for the MCP client — config, discovery, conversion, execution."""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

from aicoder.mcp.client import McpError, McpSessionManager, McpStdioClient
from aicoder.mcp.config import McpServerConfig, load_mcp_server_configs
from aicoder.mcp.tools import (
    _coerce_arguments,
    _spec_for,
    discover_mcp_tools,
    mcp_tool_name,
)
from aicoder.modes.config import tool_visible_in_mode

FIXTURE = Path(__file__).parent / "fixtures" / "fake_mcp_server.py"


def fake_config(name="fake"):
    return McpServerConfig(name=name, command=sys.executable, args=[str(FIXTURE)])


class TestConfig:
    def test_merge_project_wins(self, tmp_path):
        global_dir = tmp_path / "home"
        global_dir.mkdir()
        (global_dir / "mcp.json").write_text(json.dumps({
            "mcpServers": {
                "a": {"command": "python", "args": ["-m", "a"]},
                "b": {"command": "python", "args": ["-m", "global-b"]},
            }
        }), encoding="utf-8")
        proj = tmp_path / ".aicoder"
        proj.mkdir()
        (proj / "mcp.json").write_text(json.dumps({
            "mcpServers": {"b": {"command": "python", "args": ["-m", "project-b"]}}
        }), encoding="utf-8")

        configs = load_mcp_server_configs(str(tmp_path), global_dir=global_dir)
        assert set(configs) == {"a", "b"}
        assert configs["b"].args == ["-m", "project-b"]

    def test_disabled_flag_and_garbage_skipped(self, tmp_path):
        proj = tmp_path / ".aicoder"
        proj.mkdir()
        (proj / "mcp.json").write_text(json.dumps({
            "mcpServers": {
                "off": {"command": "x", "disabled": True},
                "nocmd": {"args": []},
                "ok": {"command": "x"},
            }
        }), encoding="utf-8")
        configs = load_mcp_server_configs(str(tmp_path), global_dir=tmp_path / "nohome")
        assert set(configs) == {"ok", "off"}
        assert configs["off"].disabled


class TestClient:
    def test_handshake_list_and_call(self):
        manager = McpSessionManager()
        try:
            client = manager.start(fake_config())
            tools = client.list_tools()
            names = [t["name"] for t in tools]
            assert "echo" in names and "add" in names and "boom" in names

            assert client.call_tool("echo", {"text": "hello mcp"}) == "hello mcp"
            assert client.call_tool("add", {"a": 2, "b": 3}) == "5"
        finally:
            manager.close_all()

    def test_tool_error_raises_mcperror(self):
        manager = McpSessionManager()
        try:
            client = manager.start(fake_config())
            try:
                client.call_tool("boom", {})
                raise AssertionError("expected McpError")
            except McpError as exc:
                assert "exploded" in str(exc)
        finally:
            manager.close_all()

    def test_broken_command_start_raises(self):
        client = McpStdioClient("bad", "definitely-not-a-command-xyz", [])
        try:
            client.start()
            raise AssertionError("expected failure")
        except McpError:
            pass


class TestDiscoveryAndConversion:
    def test_spec_carries_native_schema_and_namespaced_name(self):
        spec = _spec_for("demo", {
            "name": "fetch",
            "description": "fetch a url",
            "inputSchema": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "the url"}},
                "required": ["url"],
            },
        })
        assert spec.name == "mcp__demo__fetch"
        assert spec.raw_parameters_schema["required"] == ["url"]
        assert [p.name for p in spec.parameters] == ["url"]
        assert spec.parameters[0].required

    def test_schema_builder_uses_native_schema(self):
        from aicoder.tool_schema_builder import ToolSchemaBuilder
        from aicoder.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(_spec_for("demo", {
            "name": "fetch",
            "description": "fetch",
            "inputSchema": {
                "type": "object",
                "properties": {"n": {"type": "number"}},
                "required": ["n"],
            },
        }))
        schemas = ToolSchemaBuilder.build_prompt_message_tools(registry, "act")
        fn = next(s for s in schemas if s["function"]["name"] == "mcp__demo__fetch")
        assert fn["function"]["parameters"]["properties"]["n"]["type"] == "number"

    def test_coerce_string_arguments_to_schema_types(self):
        schema = {
            "type": "object",
            "properties": {"a": {"type": "number"}, "tags": {"type": "array"}},
        }
        coerced = _coerce_arguments(schema, {"a": "3", "tags": "[1, 2]", "note": "plain"})
        assert coerced["a"] == 3
        assert coerced["tags"] == [1, 2]
        assert coerced["note"] == "plain"

    def test_discover_end_to_end_with_warnings(self):
        manager = McpSessionManager()
        warnings = []
        try:
            configs = {
                "fake": fake_config(),
                "bad": McpServerConfig(name="bad", command="definitely-not-a-command-xyz", args=[]),
            }
            specs, handlers = discover_mcp_tools(
                ".", manager, configs, warn=warnings.append,
            )
            names = [s.name for s in specs]
            assert "mcp__fake__echo" in names and "mcp__fake__add" in names
            assert len(handlers) == len(specs)
            assert any("bad" in w for w in warnings)
            assert any("tool(s) available" in w for w in warnings)
        finally:
            manager.close_all()

    def test_mcp_visibility_act_only(self):
        name = mcp_tool_name("demo", "fetch")
        assert tool_visible_in_mode(name, "act")
        assert not tool_visible_in_mode(name, "plan")
        assert not tool_visible_in_mode(name, "sniff")


class TestHandlerExecution:
    def test_execute_through_tool_executor(self):
        from aicoder.tools.executor import ToolCoordinator, ToolExecutor
        from aicoder.tools.registry import ToolRegistry
        from aicoder.tools.result import ToolCall
        from aicoder.mcp.tools import discover_mcp_tools

        manager = McpSessionManager()
        try:
            specs, handlers = discover_mcp_tools(".", manager, {"fake": fake_config()})
            registry = ToolRegistry()
            coord = ToolCoordinator()
            for s in specs:
                registry.register(s)
            for h in handlers:
                coord.register(h)

            coder = MagicMock()
            coder.tool_registry = registry
            coder._mcp_manager = manager
            executor = ToolExecutor(coord, coder)

            result = executor.execute(
                ToolCall(name="mcp__fake__add", params={"a": "10", "b": "5"}),
                skip_permission=True,
            )
            assert result.success
            assert "15" in result.output

            err = executor.execute(
                ToolCall(name="mcp__fake__boom", params={}), skip_permission=True
            )
            assert not err.success
            assert "exploded" in (err.error or "")
        finally:
            manager.close_all()

    def test_handler_requires_approval(self):
        from aicoder.mcp.tools import McpToolHandler

        handler = McpToolHandler("mcp__x__y")
        assert handler.requires_approval is True
