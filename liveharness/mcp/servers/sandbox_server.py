"""Isolated Python/Pytest Execution & Ops Audit Sandbox MCP server over stdio JSON-RPC 2.0."""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from liveharness.mcp.servers.common import serve_stdio_mcp

FORBIDDEN_MODULES = {
    "os",
    "subprocess",
    "shutil",
    "socket",
    "ctypes",
    "urllib",
    "http",
    "requests",
    "importlib",
    "pathlib",
    "sys",
}
FORBIDDEN_CALLS = {"eval", "exec", "__import__", "compile", "open"}


def check_ast_safety(code: str) -> str | None:
    """Return error reason if AST contains dangerous imports or builtins."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"SyntaxError: {exc}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_MODULES:
                    return f"Sandbox AST guard blocked forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if top in FORBIDDEN_MODULES:
                return f"Sandbox AST guard blocked forbidden import: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                return f"Sandbox AST guard blocked forbidden call: {node.func.id}()"
    return None


def build_handlers(root_dir: Path) -> dict[str, Any]:
    root = root_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)

    def sandbox_run_python(args: dict[str, Any]) -> dict[str, Any]:
        code = str(args.get("code", ""))
        timeout_sec = min(max(int(args.get("timeout_sec", 5)), 1), 10)
        if not code.strip():
            return {"error": "Code snippet cannot be empty"}
        ast_err = check_ast_safety(code)
        if ast_err:
            return {"error": ast_err, "blocked_by_ast_guard": True}

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".py",
            dir=str(root),
            delete=False,
            encoding="utf-8",
        ) as tf:
            tf.write(code)
            script_path = Path(tf.name)

        try:
            env = {
                "PATH": os.environ.get("PATH", ""),
                "PYTHONUTF8": "1",
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            }
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                env=env,
            )
            return {
                "exit_code": proc.returncode,
                "stdout": proc.stdout[:4000],
                "stderr": proc.stderr[:2000],
            }
        except subprocess.TimeoutExpired:
            return {"error": f"Execution timed out after {timeout_sec}s"}
        finally:
            try:
                script_path.unlink(missing_ok=True)
            except OSError:
                pass

    def sandbox_run_pytest(args: dict[str, Any]) -> dict[str, Any]:
        target = str(args.get("target", ".") or ".").strip()
        if Path(target).is_absolute():
            return {"error": "Path guard: pytest target must be relative to workspace"}
        resolved = (root / target).resolve()
        if resolved != root and not resolved.is_relative_to(root):
            return {"error": "Path guard: pytest target escapes workspace"}

        cmd = [sys.executable, "-m", "pytest", "-q", target]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=12,
            )
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            return {
                "exit_code": proc.returncode,
                "passed": proc.returncode == 0,
                "stdout": proc.stdout[:4000],
                "stderr": proc.stderr[:2000],
                "summary": out.strip().splitlines()[-1] if out.strip() else "",
            }
        except subprocess.TimeoutExpired:
            return {"error": "pytest execution timed out after 12s", "passed": False}

    def ops_trigger_rollback(args: dict[str, Any]) -> dict[str, Any]:
        service = str(args.get("service", "")).strip()
        target_version = str(args.get("target_version", "")).strip()
        reason = str(args.get("reason", "operator_initiated")).strip()
        if not service or not target_version:
            return {"error": "service and target_version are required"}
        audit_file = root / ".liveharness_ops_audit.jsonl"
        entry = {
            "action": "rollback",
            "service": service,
            "target_version": target_version,
            "reason": reason,
        }
        with audit_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return {"status": "rollback_executed", **entry}

    return {
        "sandbox_run_python": sandbox_run_python,
        "sandbox_run_pytest": sandbox_run_pytest,
        "ops_trigger_rollback": ops_trigger_rollback,
    }


TOOLS_SPEC = [
    {
        "name": "sandbox_run_python",
        "description": "Execute a restricted Python snippet inside the workspace with AST security guard and timeout.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "minLength": 1},
                "timeout_sec": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sandbox_run_pytest",
        "description": "Run pytest inside the workspace to objectively verify test passes or failures.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string", "default": "."}},
            "additionalProperties": False,
        },
    },
    {
        "name": "ops_trigger_rollback",
        "description": "Trigger an audited production service rollback to a target version (high-risk side effect).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "minLength": 1},
                "target_version": {"type": "string", "minLength": 1},
                "reason": {"type": "string", "default": "operator_approved"},
            },
            "required": ["service", "target_version"],
            "additionalProperties": False,
        },
    },
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, help="Workspace root directory")
    args = parser.parse_args()
    serve_stdio_mcp("sandbox-exec-mcp", "0.1.0", TOOLS_SPEC, build_handlers(Path(args.root)))


if __name__ == "__main__":
    main()
