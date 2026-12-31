"""SQLite WAL durable event store, checkpoint persistence, and idempotency registry."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from liveharness.config import HarnessConfig
from liveharness.models import (
    CheckpointRecord,
    EvalSuiteReport,
    EventRecord,
    KvXraySnapshot,
    RunRecord,
    utc_now_iso,
)


class EventStore:
    """Thread-safe SQLite WAL store for event-sourced agent runs and checkpoints."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = self._open_connection()
        self._init_schema()

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    parent_run_id TEXT,
                    forked_from_seq INTEGER,
                    forked_from_step INTEGER,
                    scenario_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    final_answer TEXT NOT NULL DEFAULT '',
                    error TEXT,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_prefix_tokens INTEGER NOT NULL DEFAULT 0,
                    kv_hit_rate REAL NOT NULL DEFAULT 0.0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                    step_count INTEGER NOT NULL DEFAULT 0,
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    step INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    UNIQUE(run_id, seq),
                    FOREIGN KEY(run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_events_run_seq
                    ON events(run_id, seq);

                CREATE TABLE IF NOT EXISTS checkpoints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    step INTEGER NOT NULL,
                    seq INTEGER NOT NULL,
                    state_json TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    kv_snapshot_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(run_id, step),
                    FOREIGN KEY(run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_checkpoints_run_step
                    ON checkpoints(run_id, step);

                CREATE TABLE IF NOT EXISTS tool_idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    is_side_effect INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_idempotency_lookup
                    ON tool_idempotency(run_id, step, tool_name, args_hash);

                CREATE TABLE IF NOT EXISTS eval_runs (
                    eval_run_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    results_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                except sqlite3.Error:
                    pass
                self._conn.close()
                self._conn = None  # type: ignore[assignment]

    def __enter__(self) -> EventStore:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def create_run(self, run: RunRecord) -> RunRecord:
        safe_config = run.config.redacted().model_dump_json()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runs (
                    run_id, parent_run_id, forked_from_seq, forked_from_step,
                    scenario_id, title, status, mode, config_json, prompt,
                    final_answer, error, total_tokens, prompt_tokens, completion_tokens,
                    cached_prefix_tokens, kv_hit_rate, estimated_cost_usd,
                    step_count, duration_ms, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.parent_run_id,
                    run.forked_from_seq,
                    run.forked_from_step,
                    run.scenario_id,
                    run.title,
                    run.status,
                    run.mode,
                    safe_config,
                    run.prompt,
                    run.final_answer,
                    run.error,
                    run.total_tokens,
                    run.prompt_tokens,
                    run.completion_tokens,
                    run.cached_prefix_tokens,
                    run.kv_hit_rate,
                    run.estimated_cost_usd,
                    run.step_count,
                    run.duration_ms,
                    run.created_at,
                    run.updated_at,
                ),
            )
            self._conn.commit()
        return run

    def update_run(self, run: RunRecord) -> None:
        run.updated_at = utc_now_iso()
        safe_config = run.config.redacted().model_dump_json()
        with self._lock:
            self._conn.execute(
                """
                UPDATE runs SET
                    status = ?,
                    mode = ?,
                    config_json = ?,
                    final_answer = ?,
                    error = ?,
                    total_tokens = ?,
                    prompt_tokens = ?,
                    completion_tokens = ?,
                    cached_prefix_tokens = ?,
                    kv_hit_rate = ?,
                    estimated_cost_usd = ?,
                    step_count = ?,
                    duration_ms = ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (
                    run.status,
                    run.mode,
                    safe_config,
                    run.final_answer,
                    run.error,
                    run.total_tokens,
                    run.prompt_tokens,
                    run.completion_tokens,
                    run.cached_prefix_tokens,
                    run.kv_hit_rate,
                    run.estimated_cost_usd,
                    run.step_count,
                    run.duration_ms,
                    run.updated_at,
                    run.run_id,
                ),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_run(row)

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def _row_to_run(self, row: sqlite3.Row) -> RunRecord:
        return RunRecord(
            run_id=row["run_id"],
            parent_run_id=row["parent_run_id"],
            forked_from_seq=row["forked_from_seq"],
            forked_from_step=row["forked_from_step"],
            scenario_id=row["scenario_id"],
            title=row["title"],
            status=row["status"],
            mode=row["mode"],
            config=HarnessConfig.model_validate_json(row["config_json"]),
            prompt=row["prompt"],
            final_answer=row["final_answer"],
            error=row["error"],
            total_tokens=row["total_tokens"],
            prompt_tokens=row["prompt_tokens"],
            completion_tokens=row["completion_tokens"],
            cached_prefix_tokens=row["cached_prefix_tokens"],
            kv_hit_rate=row["kv_hit_rate"],
            estimated_cost_usd=row["estimated_cost_usd"],
            step_count=row["step_count"],
            duration_ms=row["duration_ms"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def append_event(
        self,
        run_id: str,
        step: int,
        event_type: str,
        payload: dict[str, Any],
        seq: int | None = None,
        ts: str | None = None,
    ) -> EventRecord:
        now_ts = ts or utc_now_iso()
        payload_json = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            if seq is None:
                row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                seq = int(row["max_seq"]) + 1
            cur = self._conn.execute(
                """
                INSERT INTO events (run_id, seq, step, event_type, payload_json, ts)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, seq, step, event_type, payload_json, now_ts),
            )
            self._conn.commit()
            event_id = cur.lastrowid
        return EventRecord(
            id=event_id,
            run_id=run_id,
            seq=seq,
            step=step,
            event_type=event_type,
            payload=payload,
            ts=now_ts,
        )

    def get_events(
        self,
        run_id: str,
        after_seq: int = 0,
        limit: int = 2000,
    ) -> list[EventRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, run_id, seq, step, event_type, payload_json, ts
                FROM events
                WHERE run_id = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (run_id, after_seq, limit),
            ).fetchall()
        return [
            EventRecord(
                id=r["id"],
                run_id=r["run_id"],
                seq=r["seq"],
                step=r["step"],
                event_type=r["event_type"],
                payload=json.loads(r["payload_json"]),
                ts=r["ts"],
            )
            for r in rows
        ]

    def get_max_seq(self, run_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return int(row["max_seq"])

    def save_checkpoint(self, checkpoint: CheckpointRecord) -> None:
        safe_config = HarnessConfig.model_validate(checkpoint.config).redacted().model_dump()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO checkpoints (
                    run_id, step, seq, state_json, config_json, kv_snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, step) DO UPDATE SET
                    seq = excluded.seq,
                    state_json = excluded.state_json,
                    config_json = excluded.config_json,
                    kv_snapshot_json = excluded.kv_snapshot_json,
                    created_at = excluded.created_at
                """,
                (
                    checkpoint.run_id,
                    checkpoint.step,
                    checkpoint.seq,
                    json.dumps(checkpoint.state, ensure_ascii=False),
                    json.dumps(safe_config, ensure_ascii=False),
                    checkpoint.kv_snapshot.model_dump_json(),
                    checkpoint.created_at,
                ),
            )
            self._conn.commit()

    def get_checkpoint(self, run_id: str, step: int) -> CheckpointRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? AND step = ?",
                (run_id, step),
            ).fetchone()
        if row is None:
            return None
        return CheckpointRecord(
            run_id=row["run_id"],
            step=row["step"],
            seq=row["seq"],
            state=json.loads(row["state_json"]),
            config=json.loads(row["config_json"]),
            kv_snapshot=KvXraySnapshot.model_validate_json(row["kv_snapshot_json"]),
            created_at=row["created_at"],
        )

    def list_checkpoints(self, run_id: str) -> list[CheckpointRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY step ASC",
                (run_id,),
            ).fetchall()
        return [
            CheckpointRecord(
                run_id=r["run_id"],
                step=r["step"],
                seq=r["seq"],
                state=json.loads(r["state_json"]),
                config=json.loads(r["config_json"]),
                kv_snapshot=KvXraySnapshot.model_validate_json(r["kv_snapshot_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def put_tool_idempotency(
        self,
        idempotency_key: str,
        run_id: str,
        step: int,
        tool_name: str,
        args_hash: str,
        result: dict[str, Any],
        is_side_effect: bool,
    ) -> None:
        now_ts = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tool_idempotency (
                    idempotency_key, run_id, step, tool_name, args_hash,
                    result_json, is_side_effect, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                    result_json = excluded.result_json
                """,
                (
                    idempotency_key,
                    run_id,
                    step,
                    tool_name,
                    args_hash,
                    json.dumps(result, ensure_ascii=False),
                    1 if is_side_effect else 0,
                    now_ts,
                ),
            )
            self._conn.commit()

    def get_tool_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT result_json, is_side_effect FROM tool_idempotency WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        return {
            "result": json.loads(row["result_json"]),
            "is_side_effect": bool(row["is_side_effect"]),
        }

    def copy_idempotency_up_to_step(
        self,
        source_run_id: str,
        target_run_id: str,
        max_step: int,
    ) -> int:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT step, tool_name, args_hash, result_json, is_side_effect, created_at
                FROM tool_idempotency
                WHERE run_id = ? AND step <= ?
                """,
                (source_run_id, max_step),
            ).fetchall()
            copied = 0
            for r in rows:
                new_key = f"{target_run_id}:{r['step']}:{r['tool_name']}:{r['args_hash']}"
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO tool_idempotency (
                        idempotency_key, run_id, step, tool_name, args_hash,
                        result_json, is_side_effect, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_key,
                        target_run_id,
                        r["step"],
                        r["tool_name"],
                        r["args_hash"],
                        r["result_json"],
                        r["is_side_effect"],
                        r["created_at"],
                    ),
                )
                copied += 1
            self._conn.commit()
        return copied

    def save_eval_report(self, report: EvalSuiteReport) -> None:
        summary = {
            "eval_run_id": report.eval_run_id,
            "mode": report.mode,
            "provider_label": report.provider_label,
            "total_tasks": report.total_tasks,
            "passed_tasks": report.passed_tasks,
            "pass_rate": report.pass_rate,
            "by_category": report.by_category,
            "duration_ms": report.duration_ms,
            "created_at": report.created_at,
        }
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO eval_runs (
                    eval_run_id, mode, summary_json, results_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    report.eval_run_id,
                    report.mode,
                    json.dumps(summary, ensure_ascii=False),
                    json.dumps([r.model_dump() for r in report.results], ensure_ascii=False),
                    report.created_at,
                ),
            )
            self._conn.commit()

    def list_eval_reports(self, limit: int = 10) -> list[EvalSuiteReport]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        reports: list[EvalSuiteReport] = []
        for r in rows:
            summary = json.loads(r["summary_json"])
            results = json.loads(r["results_json"])
            reports.append(
                EvalSuiteReport(
                    eval_run_id=summary["eval_run_id"],
                    mode=summary["mode"],
                    provider_label=summary["provider_label"],
                    total_tasks=summary["total_tasks"],
                    passed_tasks=summary["passed_tasks"],
                    pass_rate=summary["pass_rate"],
                    by_category=summary["by_category"],
                    results=results,
                    duration_ms=summary["duration_ms"],
                    created_at=summary["created_at"],
                )
            )
        return reports
