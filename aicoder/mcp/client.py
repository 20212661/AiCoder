"""McpStdioClient — minimal MCP stdio client (JSON-RPC 2.0).

Implements the subset AiCoder needs: initialize handshake, tools/list,
tools/call. No SDK dependency — the protocol over stdio is line-based
JSON-RPC 2.0, same transport family as our own TUI bridge.

Robustness rules:
  - every request has a timeout; timeouts never crash the caller
  - server crash mid-call surfaces as a clean error string
  - UTF-8 is forced on the pipes (Windows console codepages break JSON)
  - close() is idempotent; the server is expected to exit on stdin EOF
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import uuid
from queue import Queue, Empty

PROTOCOL_VERSION = "2024-11-05"
CLIENT_INFO = {"name": "aicoder", "version": "0.9"}
DISCOVERY_TIMEOUT = 10.0
CALL_TIMEOUT = 60.0


class McpError(Exception):
    pass


class McpStdioClient:
    """One spawned MCP server process."""

    def __init__(self, server_name: str, command: str, args: list[str], env: dict[str, str] | None = None):
        self.server_name = server_name
        self._argv_tail = [command] + list(args)
        self._env_extra = dict(env or {})
        self._proc: subprocess.Popen | None = None
        self._queue: Queue = Queue()
        self._reader: threading.Thread | None = None
        self._broken = False
        self._stderr_tail: list[str] = []

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Spawn the server and complete the MCP handshake."""
        if self._proc is not None:
            return
        env = os.environ.copy()
        env.update(self._env_extra)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        try:
            self._proc = subprocess.Popen(
                # literal executable prefix keeps argv handling predictable
                [self._argv_tail[0], *self._argv_tail[1:]],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
        except (OSError, ValueError) as exc:
            raise McpError(f"MCP server '{self.server_name}' failed to spawn: {exc}") from exc
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

        result = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
            timeout=DISCOVERY_TIMEOUT,
        )
        if not isinstance(result, dict):
            raise McpError(f"{self.server_name}: malformed initialize response")
        self._notify("notifications/initialized")

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
        except OSError:
            pass

    @property
    def broken(self) -> bool:
        return self._broken

    def diagnostics(self) -> str:
        return "".join(self._stderr_tail[-5:]).strip()

    # -- MCP API ------------------------------------------------------------

    def list_tools(self) -> list[dict]:
        result = self._request("tools/list", {}, timeout=DISCOVERY_TIMEOUT)
        tools = result.get("tools") if isinstance(result, dict) else None
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict) -> str:
        """Call a tool; returns concatenated text content of the result."""
        result = self._request(
            "tools/call",
            {"name": name, "arguments": arguments},
            timeout=CALL_TIMEOUT,
        )
        if not isinstance(result, dict):
            raise McpError(f"{self.server_name}: malformed tools/call response")
        parts: list[str] = []
        for block in result.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        text = "\n".join(p for p in parts if p)
        if result.get("isError"):
            raise McpError(text or f"{self.server_name}: tool {name} returned an error")
        return text or "(no output)"

    # -- JSON-RPC plumbing ---------------------------------------------------

    def _request(self, method: str, params: dict, timeout: float):
        if self._proc is None or self._proc.poll() is not None:
            self._broken = True
            detail = self.diagnostics()
            raise McpError(
                f"MCP server '{self.server_name}' is not running"
                + (f" (stderr: {detail[:200]})" if detail else "")
            )
        req_id = uuid.uuid4().hex[:12]
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        try:
            msg = self._queue.get(timeout=timeout)
        except Empty:
            raise McpError(f"MCP server '{self.server_name}' timed out on {method}")
        if "error" in msg:
            err = msg["error"] or {}
            raise McpError(
                f"MCP {self.server_name}.{method}: {err.get('message', msg['error'])}"
            )
        return msg.get("result")

    def _notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": {}})

    def _send(self, payload: dict) -> None:
        proc = self._proc
        if not proc or not proc.stdin:
            raise McpError(f"MCP server '{self.server_name}' has no stdin")
        try:
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self._broken = True
            raise McpError(f"MCP server '{self.server_name}' write failed: {exc}")

    def _read_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and "id" in msg and "method" not in msg:
                    self._queue.put(msg)
                # server notifications (logging etc.) are ignored
        except (OSError, ValueError):
            pass
        finally:
            self._broken = True

    def _drain_stderr(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        try:
            for raw in proc.stderr:
                self._stderr_tail.append(raw.decode("utf-8", errors="replace"))
                if len(self._stderr_tail) > 50:
                    self._stderr_tail.pop(0)
        except (OSError, ValueError):
            pass


class McpSessionManager:
    """Owns all started MCP clients for one Coder session."""

    def __init__(self):
        self._clients: dict[str, McpStdioClient] = {}

    def start(self, config) -> McpStdioClient:
        client = McpStdioClient(config.name, config.command, config.args, config.env)
        client.start()
        self._clients[config.name] = client
        return client

    def get(self, server_name: str) -> McpStdioClient | None:
        return self._clients.get(server_name)

    def close_all(self) -> None:
        for client in self._clients.values():
            try:
                client.close()
            except Exception:
                pass
        self._clients.clear()

    def __len__(self) -> int:
        return len(self._clients)
