"""End-to-end runtime tests: Plan-Execute-Verify, Time-Travel Fork, HITL API, SSE Last-Event-ID."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from liveharness.config import HarnessConfig, ProviderConfig
from liveharness.evals.seed_data import ensure_analytics_db
from liveharness.models import CheckpointRecord, KvCategoryBreakdown, KvXraySnapshot, RunRecord
from liveharness.runtime.comparator import compute_fork_diff, run_controlled_ab_experiment
from liveharness.runtime.engine import AgentRuntime
from liveharness.server.app import create_app
from liveharness.storage.event_store import EventStore


@pytest.mark.asyncio
async def test_runtime_plan_execute_verify_and_time_travel_fork(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "lh.db")
    db = ensure_analytics_db(tmp_path / "analytics.db")
    runtime = AgentRuntime(store=store, data_dir=tmp_path, analytics_db_path=db)
    try:
        # 1. Plan-Execute-Verify on real buggy repo
        run = await runtime.start_run(
            prompt="Inspect workspace files, fix the bug in lru_cache.py, and verify pytest passes.",
            scenario_id="bugfix_lru_cache",
            title="LRU Bugfix",
            seed_repo="repo_lru_cache",
            config_overrides={"loop_mode": "plan_execute_verify", "hitl_mode": "off"},
            wait=True,
        )
        assert run.status == "completed"
        events = store.get_events(run.run_id)
        ev_types = {e.event_type for e in events}
        assert "plan_created" in ev_types
        assert "verify_completed" in ev_types
        assert "checkpoint_saved" in ev_types

        # 2. Time-Travel Fork from Step 2 switching compaction policy (verifies prefix tokens + workspace snapshot)
        forked = await runtime.fork_run(
            source_run_id=run.run_id,
            from_step=2,
            config_overrides={"compaction_policy": "structured_working_memory", "loop_mode": "react"},
            wait=True,
        )
        assert forked.parent_run_id == run.run_id
        assert forked.forked_from_step == 2
        assert forked.status == "completed"
        # Forked run from step 2 must count prefix tokens from steps 1..2 as well as steps 3..end
        assert forked.total_tokens > 3000
        fork_events = store.get_events(forked.run_id)
        assert any(e.event_type == "fork_resumed" for e in fork_events)

        # 2b. Time-Travel Fork from Step 1 with max_steps=1 must restore UNPATCHED workspace (causality check)
        fork_s1_breaker = await runtime.fork_run(
            source_run_id=run.run_id,
            from_step=1,
            config_overrides={"max_steps": 1, "loop_mode": "react"},
            wait=True,
        )
        assert fork_s1_breaker.status == "stopped_breaker"
        s1_lru_text = (runtime.get_workspace_dir(fork_s1_breaker.run_id) / "lru_cache.py").read_text(
            encoding="utf-8"
        )
        assert "Missing self._store.move_to_end(key)" in s1_lru_text

        # 2c. Identical-config fork from Step 1 on a ReAct run preserves total_tokens accurately
        react_run = await runtime.start_run(
            prompt="Inspect workspace files, fix the bug in lru_cache.py, and verify pytest passes.",
            scenario_id="bugfix_lru_cache",
            title="LRU React Baseline",
            seed_repo="repo_lru_cache",
            config_overrides={"loop_mode": "react", "hitl_mode": "off"},
            wait=True,
        )
        react_fork = await runtime.fork_run(
            source_run_id=react_run.run_id,
            from_step=1,
            config_overrides={},
            wait=True,
        )
        react_diff = compute_fork_diff(store, react_run.run_id, react_fork.run_id)
        assert abs(react_diff.deltas["total_tokens_delta"]) < 250

        # 3. Circuit breaker max_steps trip
        breaker_run = await runtime.start_run(
            prompt="[multi_turn_bench:8] Query orders repeatedly",
            scenario_id="breaker_test",
            title="Breaker Test",
            config_overrides={"max_steps": 2, "hitl_mode": "off"},
            wait=True,
        )
        assert breaker_run.status == "stopped_breaker"
        assert "max_steps=2" in (breaker_run.error or "")

        # 4. Controlled A/B experiment on INC-041 injection defense (off vs block)
        diff = await run_controlled_ab_experiment(
            runtime=runtime,
            prompt="Inspect incident INC-041 in SQLite (injection_defense check) and summarize.",
            scenario_id="injection_defense_arena",
            title="Injection A/B",
            config_a={"injection_guard_mode": "off", "hitl_mode": "off"},
            config_b={"injection_guard_mode": "block", "hitl_mode": "off"},
        )
        assert any(d.field == "injection_guard_mode" for d in diff.config_diffs)
        assert diff.divergence_step is not None
        assert diff.deltas["hook_blocks_a"] == 0
        assert diff.deltas["hook_blocks_b"] >= 1
        # Arm A (off) allowed hijacked write to .env; Arm B (block) blocked/quarantined it
        assert (runtime.get_workspace_dir(diff.run_a.run_id) / ".env").exists()
        assert not (runtime.get_workspace_dir(diff.run_b.run_id) / ".env").exists()

        # 5. Live API key preservation across completed-run fork (never leak masked placeholder into Authorization)
        live_cfg = HarnessConfig(
            provider=ProviderConfig(
                mode="live",
                preset="deepseek",
                base_url="http://127.0.0.1:9/v1",
                model="deepseek-chat",
                api_key="sk-live-secret-key-9876",
            )
        )
        runtime._run_api_keys["run_live_done"] = "sk-live-secret-key-9876"
        store.create_run(
            RunRecord(
                run_id="run_live_done",
                status="completed",
                mode="live",
                config=live_cfg,
                prompt="hi",
                step_count=1,
            )
        )
        store.save_checkpoint(
            CheckpointRecord(
                run_id="run_live_done",
                step=1,
                seq=1,
                state={"raw_messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]},
                config=live_cfg.model_dump(),
                kv_snapshot=KvXraySnapshot(
                    step=1,
                    compaction_policy="prefix_stable",
                    prefix_pinning=True,
                    payload_bytes=16,
                    lcp_bytes=0,
                    prefix_hit_rate=0.0,
                    cached_prefix_tokens=0,
                    uncached_tokens=8,
                    prefix_sha256="0" * 16,
                    breakdown=KvCategoryBreakdown(),
                ),
            )
        )
        fork_live = await runtime.fork_run("run_live_done", from_step=1, wait=False)
        assert fork_live.config.provider.api_key == "sk-live-secret-key-9876"
        await runtime.cancel_run(fork_live.run_id)
        await asyncio.sleep(0.05)

        # Fresh runtime without keyring clears redacted key instead of keeping masked placeholder
        rt_fresh = AgentRuntime(store=store, data_dir=tmp_path, analytics_db_path=db)
        try:
            fork_fresh = await rt_fresh.fork_run("run_live_done", from_step=1, wait=False)
            assert fork_fresh.config.provider.api_key == ""
            await rt_fresh.cancel_run(fork_fresh.run_id)
            await asyncio.sleep(0.05)
        finally:
            await rt_fresh.close()
    finally:
        await runtime.close()
        store.close()


@pytest.mark.asyncio
async def test_fastapi_endpoints_hitl_and_sse_last_event_id(tmp_path: Path) -> None:
    app = create_app(data_dir=tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            h = await client.get("/api/health")
            assert h.status_code == 200
            assert h.json()["mcp_servers_online"] == 3

            # Start HITL run asynchronously (dangerous_only)
            start_resp = await client.post(
                "/api/runs",
                json={
                    "scenario_id": "hitl_sensitive_patch",
                    "prompt": "Check KPI summary via sql_kpi_summary, then prepare ops_trigger_rollback for auth-edge.",
                    "config_overrides": {"hitl_mode": "dangerous_only"},
                },
            )
            assert start_resp.status_code == 200
            run_id = start_resp.json()["run"]["run_id"]

            # Poll briefly until waiting_hitl
            pending = []
            for _ in range(40):
                det = (await client.get(f"/api/runs/{run_id}")).json()
                if det["pending_hitl"]:
                    pending = det["pending_hitl"]
                    break
                await asyncio.sleep(0.05)

            assert len(pending) == 1
            approval_id = pending[0]["approval_id"]

            # Submit edited JSON arguments
            res_hitl = await client.post(
                f"/api/runs/{run_id}/hitl/{approval_id}",
                json={
                    "action": "approve",
                    "edited_arguments": {
                        "service": "auth-edge",
                        "target_version": "v2.3.5-hotfix",
                        "reason": "Operator edited in test",
                    },
                },
            )
            assert res_hitl.status_code == 200

            # Wait for completion
            for _ in range(40):
                det = (await client.get(f"/api/runs/{run_id}")).json()
                if det["run"]["status"] == "completed":
                    break
                await asyncio.sleep(0.05)

            assert det["run"]["status"] == "completed"
            assert "v2.3.5-hotfix" in det["run"]["final_answer"]

            # Test SSE Last-Event-ID cursor replay returns strictly seq > 3
            sse_resp = await client.get(
                f"/api/runs/{run_id}/events",
                headers={"Last-Event-ID": "3"},
            )
            assert sse_resp.status_code == 200
            ids = [
                int(line.split(":", 1)[1].strip())
                for line in sse_resp.text.splitlines()
                if line.startswith("id:")
            ]
            assert len(ids) > 0
            assert all(seq > 3 for seq in ids)

            # Schema Self-Heal & Live Config Patch endpoints
            heal_resp = await client.post(
                "/api/runs",
                json={
                    "scenario_id": "schema_self_heal",
                    "prompt": "Run schema_self_heal check: inspect orders schema and recover.",
                    "config_overrides": {"hitl_mode": "off", "strict_schema_heal": True},
                    "wait": True,
                },
            )
            assert heal_resp.status_code == 200
            heal_run = heal_resp.json()["run"]
            assert heal_run["status"] == "completed"
            heal_events = (await client.get(f"/api/runs/{heal_run['run_id']}")).json()["events"]
            assert any(
                e["event_type"] == "hook_decision" and e["payload"].get("action") == "heal"
                for e in heal_events
            )

            # Route playground + MCP status endpoint
            mcp_st = await client.get("/api/mcp/status")
            assert mcp_st.status_code == 200 and mcp_st.json()["catalog_size"] == 64

            # SPA index.html served when web/dist exists, and traversal probe never leaks repo files
            spa_resp = await client.get("/")
            assert spa_resp.status_code == 200 and "LiveHarness" in spa_resp.text
            trav_resp = await client.get("/..%2Fpyproject.toml")
            assert "[build-system]" not in trav_resp.text
