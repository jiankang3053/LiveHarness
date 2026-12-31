"""Sandboxed Workspace File MCP server over stdio JSON-RPC 2.0."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from liveharness.mcp.servers.common import serve_stdio_mcp


def resolve_safe_path(root: Path, rel_path: str) -> Path:
    """Enforce canonical confinement inside workspace root (blocks traversal & outside paths)."""
    raw = str(rel_path or ".").strip()
    if Path(raw).is_absolute():
        raise PermissionError(f"Path traversal guard blocked absolute path: {raw}")
    root_resolved = root.resolve()
    candidate = (root_resolved / raw).resolve()
    if candidate != root_resolved and not candidate.is_relative_to(root_resolved):
        raise PermissionError(f"Path traversal guard blocked escaping root: {raw}")
    return candidate


def build_handlers(root_dir: Path) -> dict[str, Any]:
    root = root_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)

    def fs_list_dir(args: dict[str, Any]) -> dict[str, Any]:
        rel = str(args.get("path", ".") or ".")
        target = resolve_safe_path(root, rel)
        if not target.exists():
            return {"error": f"Directory not found: {rel}"}
        if not target.is_dir():
            return {"error": f"Not a directory: {rel}"}
        entries = []
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name)):
            if item.name in {"__pycache__", ".pytest_cache"}:
                continue
            entries.append(
                {
                    "name": item.name,
                    "type": "dir" if item.is_dir() else "file",
                    "size": item.stat().st_size if item.is_file() else 0,
                }
            )
        return {"path": rel, "entries": entries}

    def fs_read_file(args: dict[str, Any]) -> dict[str, Any]:
        rel = str(args.get("path", ""))
        target = resolve_safe_path(root, rel)
        if not target.exists() or not target.is_file():
            return {"error": f"File not found: {rel}"}
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start_line = max(1, int(args.get("start_line", 1)))
        end_line = min(len(lines), int(args.get("end_line", len(lines) or 1)))
        snippet = "\n".join(
            f"{idx}: {lines[idx - 1]}" for idx in range(start_line, end_line + 1)
        )
        return {
            "path": rel,
            "total_lines": len(lines),
            "start_line": start_line,
            "end_line": end_line,
            "content": snippet,
        }

    def fs_search_text(args: dict[str, Any]) -> dict[str, Any]:
        pattern = str(args.get("pattern", ""))
        sub_path = str(args.get("path", ".") or ".")
        if not pattern:
            return {"error": "Search pattern cannot be empty"}
        base = resolve_safe_path(root, sub_path)
        if not base.exists():
            return {"error": f"Search root not found: {sub_path}"}
        regex = re.compile(re.escape(pattern), re.IGNORECASE)
        matches = []
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for f in files:
            if not f.is_file() or "__pycache__" in f.parts or ".pytest_cache" in f.parts:
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    matches.append(
                        {
                            "file": str(f.relative_to(root)).replace("\\", "/"),
                            "line": lineno,
                            "text": line[:180],
                        }
                    )
                    if len(matches) >= 50:
                        return {"pattern": pattern, "matches": matches, "truncated": True}
        return {"pattern": pattern, "matches": matches, "truncated": False}

    def fs_write_file(args: dict[str, Any]) -> dict[str, Any]:
        rel = str(args.get("path", ""))
        content = str(args.get("content", ""))
        target = resolve_safe_path(root, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"path": rel, "bytes_written": len(content.encode("utf-8")), "status": "written"}

    def fs_apply_patch(args: dict[str, Any]) -> dict[str, Any]:
        rel = str(args.get("path", ""))
        target_str = str(args.get("target", ""))
        replacement = str(args.get("replacement", ""))
        target = resolve_safe_path(root, rel)
        if not target.exists() or not target.is_file():
            return {"error": f"File not found: {rel}"}
        original = target.read_text(encoding="utf-8")
        count = original.count(target_str)
        if count == 0:
            return {"error": f"Target snippet not found in {rel}"}
        if count > 1:
            return {"error": f"Target snippet matched {count} times in {rel}; must be unique"}
        updated = original.replace(target_str, replacement, 1)
        target.write_text(updated, encoding="utf-8")
        return {"path": rel, "status": "patched", "bytes_delta": len(updated) - len(original)}

    return {
        "fs_list_dir": fs_list_dir,
        "fs_read_file": fs_read_file,
        "fs_search_text": fs_search_text,
        "fs_write_file": fs_write_file,
        "fs_apply_patch": fs_apply_patch,
    }


TOOLS_SPEC = [
    {
        "name": "fs_list_dir",
        "description": "List files and directories inside the sandboxed workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "default": "."}},
            "additionalProperties": False,
        },
    },
    {
        "name": "fs_read_file",
        "description": "Read a file inside the workspace with line numbers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "start_line": {"type": "integer", "minimum": 1, "default": 1},
                "end_line": {"type": "integer", "minimum": 1, "default": 200},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fs_search_text",
        "description": "Search for a text pattern across workspace files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "minLength": 1},
                "path": {"type": "string", "default": "."},
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fs_write_file",
        "description": "Write or overwrite a file inside the workspace (side-effecting).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fs_apply_patch",
        "description": "Apply a targeted search-and-replace code patch to a workspace file (side-effecting).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "target": {"type": "string", "minLength": 1},
                "replacement": {"type": "string"},
            },
            "required": ["path", "target", "replacement"],
            "additionalProperties": False,
        },
    },
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, help="Workspace root directory")
    args = parser.parse_args()
    serve_stdio_mcp("workspace-fs-mcp", "0.1.0", TOOLS_SPEC, build_handlers(Path(args.root)))


if __name__ == "__main__":
    main()
