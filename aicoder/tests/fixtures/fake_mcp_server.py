"""Fake MCP server for tests — speaks JSON-RPC 2.0 over stdio.

Tools: echo(text), add(a, b), boom (always errors).
"""
import json
import sys

sys.stdin.reconfigure(encoding="utf-8", errors="replace")
sys.stdout.reconfigure(encoding="utf-8")

TOOLS = [
    {
        "name": "echo",
        "description": "Echo the given text back",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "text to echo"}},
            "required": ["text"],
        },
    },
    {
        "name": "add",
        "description": "Add two numbers",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "number", "description": "first"},
                "b": {"type": "number", "description": "second"},
            },
            "required": ["a", "b"],
        },
    },
    {"name": "boom", "description": "Always fails", "inputSchema": {"type": "object", "properties": {}}},
]


def handle(method, params):
    if method == "initialize":
        return {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "1.0"},
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "echo":
            return {"content": [{"type": "text", "text": args.get("text", "")}]}
        if name == "add":
            return {"content": [{"type": "text", "text": str(args.get("a", 0) + args.get("b", 0))}]}
        if name == "boom":
            return {"isError": True, "content": [{"type": "text", "text": "exploded"}]}
        raise KeyError(name)
    raise KeyError(method)


for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue  # notifications need no response
    try:
        result = handle(msg.get("method"), msg.get("params") or {})
        resp = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
    except KeyError as exc:
        resp = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": f"unknown {exc}"}}
    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
    sys.stdout.flush()
