"""Tests for SQLite WAL EventStore, Last-Event-ID replay, and byte-level KV-Cache X-Ray."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from liveharness.config import HarnessConfig, ProviderConfig
from liveharness.context.compactor import CompactionState, compact_messages
from liveharness.context.kv_xray import KvXrayAnalyzer
from liveharness.models import CheckpointRecord, KvCategoryBreakdown, KvXraySnapshot, RunRecord
from liveharness.storage.event_store import EventStore


def test_event_store_wal_monotonic_seq_and_api_key_redaction(tmp_path: Path) -> None:
    db_path = tmp_path / "events.db"
    with EventStore(db_path) as store:
        cfg = HarnessConfig(
            provider=ProviderConfig(
                mode="live",
                preset="deepseek",
                base_url="https://api.deepseek.com/v1",
                model="deepseek-chat",
                api_key="sk-secret-value-1234567890",
            )
        )
        run = RunRecord(run_id="run_t1", title="Redaction Test", config=cfg, prompt="hello")
        store.create_run(run)

        for i in range(1, 6):
            ev = store.append_event("run_t1", step=1, event_type="step_tick", payload={"i": i})
            assert ev.seq == i

        replayed = store.get_events("run_t1", after_seq=3)
        assert [e.seq for e in replayed] == [4, 5]

        # Ensure raw secret key never hits SQLite disk
        raw_conn = sqlite3.connect(str(db_path))
        row = raw_conn.execute("SELECT config_json FROM runs WHERE run_id='run_t1'").fetchone()
        raw_conn.close()
        assert "sk-secret-value-1234567890" not in row[0]
        assert "sk-s...7890" in row[0]

        snap = KvXraySnapshot(
            step=1,
            compaction_policy="prefix_stable",
            prefix_pinning=True,
            payload_bytes=512,
            lcp_bytes=400,
            prefix_hit_rate=0.7812,
            cached_prefix_tokens=100,
            uncached_tokens=28,
            prefix_sha256="0123456789abcdef",
            breakdown=KvCategoryBreakdown(system=50, tools=50, history=28, total_prompt_tokens=128),
        )
        store.save_checkpoint(
            CheckpointRecord(
                run_id="run_t1",
                step=1,
                seq=5,
                state={"raw_messages": []},
                config=cfg.model_dump(),
                kv_snapshot=snap,
            )
        )
        loaded_cp = store.get_checkpoint("run_t1", 1)
        assert loaded_cp is not None
        assert loaded_cp.seq == 5
        assert "sk-secret-value-1234567890" not in json.dumps(loaded_cp.config)


def test_kv_xray_prefix_stable_beats_sliding_window_and_unpinned() -> None:
    tools = [{"type": "function", "function": {"name": "sql_query_readonly", "parameters": {"type": "object"}}}]

    def _run_sim(policy: str, pinning: bool) -> float:
        analyzer = KvXrayAnalyzer()
        state = CompactionState()
        msgs = [
            {"role": "system", "content": "You are a strict SQL analyst."},
            {"role": "user", "content": "Compute regional revenue across 14 turns."},
        ]
        rates = []
        for turn in range(1, 15):
            wire, _, _, state = compact_messages(
                raw_messages=msgs,
                policy=policy,
                keep_recent_turns=2,
                trigger_ratio=0.6,
                context_window_tokens=1400,
                prefix_pinning=pinning,
                tools_tokens=120,
                step=turn,
                state=state,
            )
            snap, _ = analyzer.analyze(
                step=turn,
                model="liveharness-wire-v1",
                messages=wire,
                tools=tools,
                temperature=0.0,
                compaction_policy=policy,
                prefix_pinning=pinning,
                context_window_tokens=1400,
            )
            if turn > 1:
                rates.append(snap.prefix_hit_rate)
            msgs.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": f"c{turn}", "type": "function", "function": {"name": "sql_query_readonly", "arguments": "{}"}}],
                }
            )
            msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": f"c{turn}",
                    "name": "sql_query_readonly",
                    "content": f"row {turn}: " + ("telemetry payload " * 14),
                }
            )
        return sum(rates) / len(rates)

    hit_stable = _run_sim("prefix_stable", True)
    hit_sliding = _run_sim("sliding_window", True)
    hit_unpinned = _run_sim("prefix_stable", False)

    assert hit_stable > hit_sliding
    assert hit_stable > hit_unpinned
    assert hit_unpinned < 0.5


def test_sliding_window_never_creates_orphan_tool_message() -> None:
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "function": {"name": "a"}}]},
        {"role": "tool", "tool_call_id": "1", "name": "a", "content": "res1"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "2", "function": {"name": "b"}}]},
        {"role": "tool", "tool_call_id": "2", "name": "b", "content": "res2"},
        {"role": "assistant", "content": "done"},
    ]
    compacted, triggered, _, _ = compact_messages(
        raw_messages=msgs,
        policy="sliding_window",
        keep_recent_turns=1,
        trigger_ratio=0.1,
        context_window_tokens=100,
        prefix_pinning=True,
    )
    assert triggered
    non_sys = [m for m in compacted if m["role"] != "system"]
    assert non_sys[0]["role"] != "tool"
