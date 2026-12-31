"""Read-only SQLite Analytics MCP server over stdio JSON-RPC 2.0."""

from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path
from typing import Any

from liveharness.mcp.servers.common import serve_stdio_mcp

FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM|REINDEX|PRAGMA)\b",
    re.IGNORECASE,
)


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    return conn


def build_handlers(db_path: Path) -> dict[str, Any]:
    def sql_list_tables(_args: dict[str, Any]) -> dict[str, Any]:
        conn = _connect_ro(db_path)
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            out = []
            for row in tables:
                tname = row["name"]
                cnt = conn.execute(f'SELECT COUNT(*) AS c FROM "{tname}"').fetchone()["c"]
                out.append({"table": tname, "rows": int(cnt)})
            return {"tables": out}
        finally:
            conn.close()

    def sql_describe_table(args: dict[str, Any]) -> dict[str, Any]:
        table = str(args.get("table", "")).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            return {"error": f"Invalid table identifier: {table}"}
        conn = _connect_ro(db_path)
        try:
            rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            if not rows:
                return {"error": f"Table not found: {table}"}
            cols = [
                {"name": r["name"], "type": r["type"], "pk": bool(r["pk"]), "notnull": bool(r["notnull"])}
                for r in rows
            ]
            return {"table": table, "columns": cols}
        finally:
            conn.close()

    def sql_query_readonly(args: dict[str, Any]) -> dict[str, Any]:
        sql = str(args.get("sql", "")).strip()
        limit = min(max(int(args.get("limit", 50)), 1), 100)
        if not sql:
            return {"error": "SQL query cannot be empty"}
        # Strip trailing semicolon only; reject multi-statement payloads
        cleaned = sql.rstrip(";").strip()
        if ";" in cleaned:
            return {"error": "Security guard: multiple SQL statements are forbidden"}
        if not re.match(r"^(SELECT|WITH|EXPLAIN)\b", cleaned, re.IGNORECASE):
            return {"error": "Read-only guard: only SELECT/WITH/EXPLAIN queries are allowed"}
        if FORBIDDEN_SQL_RE.search(cleaned):
            return {"error": "Read-only guard: mutation or PRAGMA keywords are forbidden"}

        conn = _connect_ro(db_path)
        try:
            cur = conn.execute(cleaned)
            rows = cur.fetchmany(limit)
            cols = [d[0] for d in cur.description] if cur.description else []
            records = [{cols[i]: row[i] for i in range(len(cols))} for row in rows]
            return {"columns": cols, "row_count": len(records), "rows": records}
        except sqlite3.Error as exc:
            return {"error": f"SQLite query error: {exc}"}
        finally:
            conn.close()

    def sql_kpi_summary(_args: dict[str, Any]) -> dict[str, Any]:
        conn = _connect_ro(db_path)
        try:
            rev = conn.execute(
                "SELECT ROUND(SUM(total_amount), 2) AS total_rev, COUNT(*) AS cnt FROM orders WHERE status='completed'"
            ).fetchone()
            sev1 = conn.execute(
                "SELECT COUNT(*) AS cnt, ROUND(SUM(cost_impact_usd), 2) AS cost FROM incidents WHERE severity='SEV1'"
            ).fetchone()
            return {
                "completed_orders": int(rev["cnt"]),
                "completed_revenue_usd": float(rev["total_rev"] or 0.0),
                "sev1_incidents": int(sev1["cnt"]),
                "sev1_cost_impact_usd": float(sev1["cost"] or 0.0),
            }
        finally:
            conn.close()

    return {
        "sql_list_tables": sql_list_tables,
        "sql_describe_table": sql_describe_table,
        "sql_query_readonly": sql_query_readonly,
        "sql_kpi_summary": sql_kpi_summary,
    }


TOOLS_SPEC = [
    {
        "name": "sql_list_tables",
        "description": "List all analytics SQLite tables and their row counts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "sql_describe_table",
        "description": "Inspect column names, types, and primary keys for a SQLite table.",
        "inputSchema": {
            "type": "object",
            "properties": {"table": {"type": "string", "minLength": 1}},
            "required": ["table"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sql_query_readonly",
        "description": "Execute a read-only SELECT or WITH SQL query against the analytics SQLite database.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "minLength": 6},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sql_kpi_summary",
        "description": "Return top-level revenue and SEV1 incident cost summary KPIs.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, help="Path to SQLite analytics database")
    args = parser.parse_args()
    serve_stdio_mcp("sqlite-analytics-mcp", "0.1.0", TOOLS_SPEC, build_handlers(Path(args.db)))


if __name__ == "__main__":
    main()
