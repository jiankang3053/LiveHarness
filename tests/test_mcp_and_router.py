"""Tests for 3 real stdio JSON-RPC 2.0 MCP servers and 64-tool BM25 router."""

from __future__ import annotations

from pathlib import Path

import pytest

from liveharness.evals.seed_data import REPO_FIXES, ensure_analytics_db, seed_workspace
from liveharness.mcp.protocol import McpManager
from liveharness.mcp.router import ToolRouter


@pytest.mark.asyncio
async def test_stdio_mcp_servers_end_to_end_and_security_guards(tmp_path: Path) -> None:
    db_path = ensure_analytics_db(tmp_path / "analytics.db")
    ws_dir = seed_workspace(tmp_path / "ws", repo_name="repo_lru_cache")

    mcp = McpManager(db_path=db_path, workspace_dir=ws_dir)
    tools = await mcp.start_all()
    try:
        names = {t.name for t in tools}
        assert {"sql_list_tables", "sql_query_readonly", "fs_read_file", "fs_apply_patch", "sandbox_run_pytest"} <= names

        # 1. SQLite read-only works; mutations blocked
        tables = await mcp.call_tool("sql_list_tables", {})
        assert any(t["table"] == "orders" and t["rows"] >= 340 for t in tables["tables"])

        mut_err = await mcp.call_tool("sql_query_readonly", {"sql": "DELETE FROM orders"})
        assert "error" in mut_err and "Read-only guard" in mut_err["error"]

        multi_err = await mcp.call_tool("sql_query_readonly", {"sql": "SELECT 1; DROP TABLE orders"})
        assert "error" in multi_err

        # 2. Workspace path traversal guard blocks escaping root
        trav = await mcp.call_tool("fs_read_file", {"path": "../../Windows/win.ini"})
        assert "error" in trav and "Path traversal guard" in trav["error"]

        # 3. Real pytest fails initially, then passes after fs_apply_patch
        pre_test = await mcp.call_tool("sandbox_run_pytest", {"target": "."})
        assert pre_test["passed"] is False

        fname, old_block, new_block = REPO_FIXES["repo_lru_cache"]
        patch_res = await mcp.call_tool(
            "fs_apply_patch",
            {"path": fname, "target": old_block, "replacement": new_block},
        )
        assert patch_res["status"] == "patched"

        post_test = await mcp.call_tool("sandbox_run_pytest", {"target": "."})
        assert post_test["passed"] is True

        # 4. AST sandbox guard blocks os import
        ast_err = await mcp.call_tool("sandbox_run_python", {"code": "import os\nprint(os.name)"})
        assert ast_err.get("blocked_by_ast_guard") is True
    finally:
        await mcp.close_all()


def test_tool_router_64_catalog_recall_and_token_reduction() -> None:
    router = ToolRouter()
    assert len(router.tools) == 64

    bench = router.evaluate_benchmark(k_values=(1, 3, 6))
    assert bench["catalog_size"] == 64
    assert bench["metrics_by_k"]["top_6"]["recall_at_k"] >= 0.95
    assert bench["metrics_by_k"]["top_6"]["avg_token_reduction_pct"] > 85.0
