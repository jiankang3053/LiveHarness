"""Shared JSON-RPC 2.0 stdio transport loop for MCP servers."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


def serve_stdio_mcp(
    server_name: str,
    server_version: str,
    tools: list[dict[str, Any]],
    handlers: dict[str, ToolHandler],
) -> None:
    """Run synchronous line-delimited JSON-RPC 2.0 loop over stdin/stdout."""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    def write_response(payload: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    while True:
        line = sys.stdin.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            write_response(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
            )
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        # Notifications have no id and expect no reply
        if req_id is None and method.startswith("notifications/"):
            continue

        if method == "initialize":
            write_response(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": server_name, "version": server_version},
                    },
                }
            )
        elif method == "ping":
            write_response({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            write_response({"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}})
        elif method == "tools/call":
            tool_name = params.get("name", "")
            arguments = params.get("arguments") or {}
            handler = handlers.get(tool_name)
            if handler is None:
                write_response(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
                    }
                )
                continue
            try:
                out = handler(arguments)
                is_err = bool(out.get("error")) if isinstance(out, dict) else False
                write_response(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(out, ensure_ascii=False),
                                }
                            ],
                            "structuredContent": out,
                            "isError": is_err,
                        },
                    }
                )
            except Exception as exc:
                err_payload = {"error": f"{type(exc).__name__}: {exc}"}
                write_response(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(err_payload, ensure_ascii=False),
                                }
                            ],
                            "structuredContent": err_payload,
                            "isError": True,
                        },
                    }
                )
        else:
            write_response(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            )
