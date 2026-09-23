"""MCP server configuration — global + project config merge.

Format (Claude Code compatible), resolved from
``~/.aicoder/mcp.json`` (global) and ``<root>/.aicoder/mcp.json``
(project; per-server entries override the global file):

    {
      "mcpServers": {
        "fetch": {
          "command": "python",
          "args": ["-m", "some.mcp.server"],
          "env": {"KEY": "value"},
          "disabled": false
        }
      }
    }
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class McpServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    disabled: bool = False


def _parse_config(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return servers if isinstance(servers, dict) else {}


def load_mcp_server_configs(root: str = "", global_dir: Path | None = None) -> dict[str, McpServerConfig]:
    """Merged server configs (project entries win per server name)."""
    merged: dict[str, dict] = {}

    global_path = (global_dir or Path.home() / ".aicoder") / "mcp.json"
    merged.update(_parse_config(global_path))

    if root:
        merged.update(_parse_config(Path(root) / ".aicoder" / "mcp.json"))

    configs: dict[str, McpServerConfig] = {}
    for name, raw in merged.items():
        if not isinstance(raw, dict) or not raw.get("command"):
            continue
        configs[name] = McpServerConfig(
            name=name,
            command=str(raw["command"]),
            args=[str(a) for a in raw.get("args", []) or []],
            env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
            disabled=bool(raw.get("disabled", False)),
        )
    return configs
