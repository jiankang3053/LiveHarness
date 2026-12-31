"""Async JSON-RPC 2.0 stdio MCP client and multi-server manager."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from liveharness.config import get_project_root
from liveharness.models import ToolDefinition

DANGEROUS_TOOLS = {"fs_write_file", "fs_apply_patch", "sandbox_run_python", "ops_trigger_rollback"}
SIDE_EFFECT_TOOLS = {"fs_write_file", "fs_apply_patch", "sandbox_run_python", "ops_trigger_rollback"}


@dataclass
class McpServerStatus:
    name: str
    command: list[str]
    connected: bool = False
    pid: int | None = None
    tool_count: int = 0
    tools: list[str] = field(default_factory=list)
    last_latency_ms: float = 0.0
    error: str | None = None


class StdioMcpClient:
    """Async JSON-RPC 2.0 client over subprocess stdin/stdout."""

    def __init__(self, name: str, command: list[str], cwd: Path | None = None) -> None:
        self.name = name
        self.command = command
        self.cwd = cwd or get_project_root()
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._req_id = 0
        self._tools: list[dict[str, Any]] = []
        self._last_latency_ms: float = 0.0
        self._error: str | None = None

    async def start(self) -> list[dict[str, Any]]:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONPATH"] = str(get_project_root()) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        t0 = time.perf_counter()
        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.cwd),
            env=env,
        )
        await self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "liveharness", "version": "0.1.0"},
            },
        )
        await self._notify("notifications/initialized", {})
        res = await self._rpc("tools/list", {})
        self._tools = list(res.get("tools") or [])
        self._last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self._error = None
        return self._tools

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            raise RuntimeError(f"MCP client {self.name} is not started")
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(line)
        await self._proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
        async with self._lock:
            if not self._proc or not self._proc.stdin or not self._proc.stdout:
                raise RuntimeError(f"MCP client {self.name} is not running")
            if self._proc.returncode is not None:
                raise RuntimeError(
                    f"MCP server {self.name} exited unexpectedly with code {self._proc.returncode}"
                )
            self._req_id += 1
            req_id = self._req_id
            req = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            line = (json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8")
            t0 = time.perf_counter()
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

            raw_line = await asyncio.wait_for(self._proc.stdout.readline(), timeout=timeout)
            self._last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if not raw_line:
                stderr_bytes = b""
                if self._proc.stderr:
                    try:
                        stderr_bytes = await asyncio.wait_for(self._proc.stderr.read(1024), timeout=0.5)
                    except TimeoutError:
                        pass
                err_txt = stderr_bytes.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"MCP server {self.name} closed stdout ({err_txt})")

            resp = json.loads(raw_line.decode("utf-8"))
            if "error" in resp:
                err_obj = resp["error"]
                raise RuntimeError(f"MCP RPC error ({err_obj.get('code')}): {err_obj.get('message')}")
            return resp.get("result") or {}

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await self._rpc(
            "tools/call",
            {"name": tool_name, "arguments": arguments},
            timeout=18.0,
        )
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        content = result.get("content") or []
        if content and isinstance(content[0], dict):
            txt = content[0].get("text", "")
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return {"output": txt}
        return {"result": result}

    def status(self) -> McpServerStatus:
        alive = self._proc is not None and self._proc.returncode is None
        return McpServerStatus(
            name=self.name,
            command=self.command,
            connected=alive,
            pid=self._proc.pid if alive and self._proc else None,
            tool_count=len(self._tools),
            tools=[t["name"] for t in self._tools],
            last_latency_ms=self._last_latency_ms,
            error=self._error,
        )

    async def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin and not self._proc.stdin.is_closing():
                self._proc.stdin.close()
        except Exception:
            pass
        if self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=2.0)
            except TimeoutError:
                self._proc.kill()
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                except TimeoutError:
                    pass
        self._proc = None


class McpManager:
    """Manages the 3 stdio JSON-RPC 2.0 MCP servers for a workspace + analytics DB."""

    def __init__(self, db_path: Path, workspace_dir: Path) -> None:
        self.db_path = db_path
        self.workspace_dir = workspace_dir
        self.clients: dict[str, StdioMcpClient] = {
            "sqlite_server": StdioMcpClient(
                name="sqlite_server",
                command=[
                    sys.executable,
                    "-u",
                    "-m",
                    "liveharness.mcp.servers.sqlite_server",
                    "--db",
                    str(db_path),
                ],
            ),
            "workspace_server": StdioMcpClient(
                name="workspace_server",
                command=[
                    sys.executable,
                    "-u",
                    "-m",
                    "liveharness.mcp.servers.workspace_server",
                    "--root",
                    str(workspace_dir),
                ],
            ),
            "sandbox_server": StdioMcpClient(
                name="sandbox_server",
                command=[
                    sys.executable,
                    "-u",
                    "-m",
                    "liveharness.mcp.servers.sandbox_server",
                    "--root",
                    str(workspace_dir),
                ],
            ),
        }
        self._tool_to_server: dict[str, str] = {}
        self._tool_defs: dict[str, ToolDefinition] = {}

    async def start_all(self) -> list[ToolDefinition]:
        self._tool_to_server.clear()
        self._tool_defs.clear()
        for srv_name, client in self.clients.items():
            tools = await client.start()
            domain = (
                "sql"
                if srv_name == "sqlite_server"
                else ("workspace" if srv_name == "workspace_server" else "sandbox")
            )
            for spec in tools:
                tname = spec["name"]
                self._tool_to_server[tname] = srv_name
                self._tool_defs[tname] = ToolDefinition(
                    name=tname,
                    description=spec.get("description", ""),
                    parameters=spec.get("inputSchema") or {"type": "object", "properties": {}},
                    domain=domain,
                    tags=[domain, srv_name],
                    server=srv_name,
                    dangerous=tname in DANGEROUS_TOOLS,
                    side_effect=tname in SIDE_EFFECT_TOOLS,
                    executable=True,
                )
        return list(self._tool_defs.values())

    def get_tool_definitions(self) -> list[ToolDefinition]:
        return list(self._tool_defs.values())

    def get_tool(self, tool_name: str) -> ToolDefinition | None:
        return self._tool_defs.get(tool_name)

    def has_tool(self, tool_name: str) -> bool:
        return tool_name in self._tool_to_server

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        srv_name = self._tool_to_server.get(tool_name)
        if not srv_name:
            return {
                "error": f"Tool '{tool_name}' is catalog-only (not mounted on live stdio MCP servers)."
            }
        client = self.clients[srv_name]
        return await client.call_tool(tool_name, arguments)

    def statuses(self) -> list[McpServerStatus]:
        return [c.status() for c in self.clients.values()]

    async def close_all(self) -> None:
        for client in self.clients.values():
            await client.close()
