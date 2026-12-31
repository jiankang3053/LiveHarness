"""FastAPI REST & Last-Event-ID SSE application for LiveHarness Studio."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from liveharness import __version__
from liveharness.benchmarks import run_all_offline_benchmarks
from liveharness.config import (
    PROVIDER_PRESETS,
    ProviderConfig,
    get_data_dir,
    get_project_root,
)
from liveharness.evals.runner import run_eval_suite
from liveharness.evals.seed_data import ensure_analytics_db
from liveharness.evals.tasks import DEMO_SCENARIOS, EVAL_TASKS
from liveharness.hooks.schema_guard import validate_tool_arguments
from liveharness.llm.wire_testbed import wire_testbed_router
from liveharness.mcp.protocol import McpManager
from liveharness.models import HitlDecisionRequest, ToolCallRequest
from liveharness.runtime.comparator import compute_fork_diff, run_controlled_ab_experiment
from liveharness.runtime.engine import AgentRuntime
from liveharness.storage.event_store import EventStore


class StartRunBody(BaseModel):
    prompt: str = ""
    scenario_id: str = "custom"
    title: str = ""
    config_overrides: dict[str, Any] = Field(default_factory=dict)
    wait: bool = False


class ForkRunBody(BaseModel):
    from_step: int = Field(ge=0)
    config_overrides: dict[str, Any] = Field(default_factory=dict)
    title: str | None = None
    wait: bool = False


class RoutePlaygroundBody(BaseModel):
    query: str
    mode: str = "dynamic_topk"
    top_k: int = Field(default=6, ge=1, le=64)


class InvokeMcpBody(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class AbExperimentBody(BaseModel):
    scenario_id: str = "injection_defense_arena"
    prompt: str = ""
    title: str = "Controlled A/B Experiment"
    config_a: dict[str, Any] = Field(default_factory=dict)
    config_b: dict[str, Any] = Field(default_factory=dict)


class EvalRunBody(BaseModel):
    mode: str = "testbed"
    task_ids: list[str] | None = None


def create_app(data_dir: Path | None = None) -> FastAPI:
    resolved_data = data_dir or get_data_dir()
    resolved_data.mkdir(parents=True, exist_ok=True)
    db_path = resolved_data / "liveharness.db"
    analytics_db = ensure_analytics_db(resolved_data / "analytics.db")
    lab_ws = resolved_data / "workspaces" / "_mcp_lab"
    lab_ws.mkdir(parents=True, exist_ok=True)

    store = EventStore(db_path)
    runtime = AgentRuntime(store=store, data_dir=resolved_data, analytics_db_path=analytics_db)
    lab_mcp = McpManager(db_path=analytics_db, workspace_dir=lab_ws)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            live_tools = await lab_mcp.start_all()
            runtime.router.merge_live_tools(live_tools)
        except Exception:
            # Keep server resilient even if lab subprocess fails on constrained env
            pass
        try:
            yield
        finally:
            await runtime.close()
            await lab_mcp.close_all()
            store.close()

    app = FastAPI(title="LiveHarness Studio API", version=__version__, lifespan=lifespan)
    app.state.store = store
    app.state.runtime = runtime
    app.state.lab_mcp = lab_mcp

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(wire_testbed_router, prefix="/wire-testbed")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        cfg = runtime.default_config
        return {
            "status": "ok",
            "version": __version__,
            "mode": "testbed" if cfg.provider.is_wire_testbed() else "live",
            "provider": cfg.provider.redacted().model_dump(),
            "mcp_servers_online": sum(1 for s in lab_mcp.statuses() if s.connected),
        }

    @app.get("/api/config/defaults")
    async def get_default_config() -> dict[str, Any]:
        return {
            "config": runtime.default_config.redacted().model_dump(),
            "presets": PROVIDER_PRESETS,
            "is_wire_testbed": runtime.default_config.provider.is_wire_testbed(),
        }

    @app.put("/api/config/defaults")
    async def update_default_config(patch: dict[str, Any]) -> dict[str, Any]:
        updated = runtime.set_default_config(patch)
        return {
            "config": updated.redacted().model_dump(),
            "is_wire_testbed": updated.provider.is_wire_testbed(),
        }

    @app.post("/api/provider/test")
    async def test_provider_connection(payload: dict[str, Any]) -> dict[str, Any]:
        prov = ProviderConfig.model_validate(payload)
        if prov.is_wire_testbed():
            return {
                "ok": True,
                "mode": "testbed",
                "message": "LOCAL WIRE TESTBED (Zero-Key Mode) is ready via in-process HTTP/SSE /wire-testbed/v1/chat/completions.",
            }
        base = (prov.base_url or PROVIDER_PRESETS.get(prov.preset, {}).get("base_url", "")).rstrip("/")
        if not base:
            return {"ok": False, "mode": "live", "message": "Missing base_url for live provider"}
        t0 = time.perf_counter()
        is_local = "127.0.0.1" in base or "localhost" in base
        try:
            async with httpx.AsyncClient(timeout=10.0, trust_env=not is_local) as client:
                resp = await client.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {prov.api_key}", "Content-Type": "application/json"},
                    json={
                        "model": prov.model,
                        "messages": [{"role": "user", "content": "Reply with OK"}],
                        "max_tokens": 8,
                        "temperature": 0,
                    },
                )
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if resp.status_code < 400:
                return {"ok": True, "mode": "live", "latency_ms": ms, "message": f"Connected to {prov.model} ({ms} ms)"}
            return {"ok": False, "mode": "live", "latency_ms": ms, "message": f"HTTP {resp.status_code}: {resp.text[:240]}"}
        except Exception as exc:
            return {"ok": False, "mode": "live", "message": f"{type(exc).__name__}: {exc}"}

    @app.get("/api/scenarios")
    async def list_scenarios() -> dict[str, Any]:
        return {"scenarios": [s.model_dump() for s in DEMO_SCENARIOS]}

    @app.get("/api/runs")
    async def list_runs(limit: int = Query(default=40, ge=1, le=200)) -> dict[str, Any]:
        runs = store.list_runs(limit=limit)
        return {"runs": [r.model_dump() for r in runs]}

    @app.post("/api/runs")
    async def start_run(body: StartRunBody) -> dict[str, Any]:
        scenario = next((s for s in DEMO_SCENARIOS if s.id == body.scenario_id), None)
        prompt = body.prompt.strip() or (scenario.prompt if scenario else "")
        if not prompt:
            raise HTTPException(status_code=400, detail="prompt or valid scenario_id is required")
        title = body.title.strip() or (scenario.title if scenario else f"Custom: {prompt[:48]}")
        merged_overrides = dict(scenario.recommended_config if scenario else {})
        # Apply explicit overrides on top
        for k, v in body.config_overrides.items():
            if isinstance(v, dict) and isinstance(merged_overrides.get(k), dict):
                merged_overrides[k] = {**merged_overrides[k], **v}
            else:
                merged_overrides[k] = v

        run = await runtime.start_run(
            prompt=prompt,
            scenario_id=body.scenario_id,
            title=title,
            config_overrides=merged_overrides,
            seed_repo=scenario.seed_repo if scenario else None,
            seed_files=scenario.seed_files if scenario else None,
            wait=body.wait,
        )
        return {"run": run.model_dump()}

    @app.get("/api/runs/{run_id}")
    async def get_run_detail(run_id: str) -> dict[str, Any]:
        run = store.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        events = store.get_events(run_id, limit=5000)
        checkpoints = store.list_checkpoints(run_id)
        pending_hitl = runtime.hitl.list_pending(run_id)
        return {
            "run": run.model_dump(),
            "events": [e.model_dump() for e in events],
            "checkpoints": [c.model_dump() for c in checkpoints],
            "pending_hitl": [h.model_dump() for h in pending_hitl],
        }

    @app.patch("/api/runs/{run_id}/config")
    async def patch_run_config(run_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        updated = runtime.update_run_config(run_id, patch)
        if not updated:
            raise HTTPException(status_code=404, detail="Run not found")
        return {"config": updated.redacted().model_dump()}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(run_id: str) -> dict[str, Any]:
        cancelled = await runtime.cancel_run(run_id)
        return {"cancelled": cancelled}

    @app.get("/api/runs/{run_id}/events")
    async def stream_run_events(
        run_id: str,
        request: Request,
        last_event_id: int | None = Query(default=None),
    ) -> StreamingResponse:
        run = store.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")

        hdr_id = request.headers.get("last-event-id")
        cursor = 0
        if hdr_id and hdr_id.isdigit():
            cursor = int(hdr_id)
        elif last_event_id is not None:
            cursor = last_event_id

        async def event_generator() -> AsyncIterator[bytes]:
            nonlocal cursor
            q = runtime.subscribe(run_id)
            try:
                # 1. Replay persisted WAL events after cursor
                backlog = store.get_events(run_id, after_seq=cursor, limit=5000)
                for ev in backlog:
                    if ev.seq > cursor:
                        cursor = ev.seq
                        frame = f"id: {ev.seq}\nevent: {ev.event_type}\ndata: {ev.model_dump_json()}\n\n"
                        yield frame.encode("utf-8")

                # Check if run already reached terminal state
                latest_run = store.get_run(run_id)
                if latest_run and latest_run.status in ("completed", "failed", "stopped_breaker", "cancelled"):
                    yield b"event: stream_end\ndata: {\"status\":\"terminal\"}\n\n"
                    return

                # 2. Stream live events with keepalive heartbeat
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=12.0)
                    except TimeoutError:
                        yield b": keepalive\n\n"
                        continue
                    if item is None:
                        yield b"event: stream_end\ndata: {\"status\":\"completed\"}\n\n"
                        break
                    if item.seq > cursor:
                        cursor = item.seq
                        frame = f"id: {item.seq}\nevent: {item.event_type}\ndata: {item.model_dump_json()}\n\n"
                        yield frame.encode("utf-8")
            finally:
                runtime.unsubscribe(run_id, q)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/runs/{run_id}/fork")
    async def fork_run(run_id: str, body: ForkRunBody) -> dict[str, Any]:
        try:
            forked = await runtime.fork_run(
                source_run_id=run_id,
                from_step=body.from_step,
                config_overrides=body.config_overrides,
                title=body.title,
                wait=body.wait,
            )
            return {"run": forked.model_dump()}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/hitl/{approval_id}")
    async def resolve_hitl(
        run_id: str,
        approval_id: str,
        body: HitlDecisionRequest,
    ) -> dict[str, Any]:
        pending = next((p for p in runtime.hitl.list_pending(run_id) if p.approval_id == approval_id), None)
        if pending is None:
            raise HTTPException(status_code=404, detail="Pending HITL request not found")

        if body.action == "approve" and body.edited_arguments is not None:
            tool_def = runtime.router.get_tool(pending.tool_name)
            tc = ToolCallRequest(id="hitl_edit", name=pending.tool_name, arguments=body.edited_arguments)
            ok, err, _ = validate_tool_arguments(tc, tool_def, strict_schema_heal=True)
            if not ok:
                raise HTTPException(status_code=422, detail=err)

        resolved = runtime.hitl.resolve(run_id, approval_id, body)
        if not resolved:
            raise HTTPException(status_code=404, detail="HITL request already resolved")
        return {"resolved": True, "approval_id": approval_id, "action": body.action}

    @app.get("/api/compare")
    async def compare_runs(run_a: str = Query(...), run_b: str = Query(...)) -> dict[str, Any]:
        try:
            report = compute_fork_diff(store, run_a, run_b)
            return {"report": report.model_dump()}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/experiments/ab")
    async def run_ab_experiment(body: AbExperimentBody) -> dict[str, Any]:
        scenario = next((s for s in DEMO_SCENARIOS if s.id == body.scenario_id), None)
        prompt = body.prompt.strip() or (scenario.prompt if scenario else "Query Q4 APAC revenue")
        report = await run_controlled_ab_experiment(
            runtime=runtime,
            prompt=prompt,
            scenario_id=body.scenario_id,
            title=body.title,
            config_a={**(scenario.recommended_config if scenario else {}), **body.config_a},
            config_b={**(scenario.recommended_config if scenario else {}), **body.config_b},
            seed_repo=scenario.seed_repo if scenario else None,
            seed_files=scenario.seed_files if scenario else None,
        )
        return {"report": report.model_dump()}

    @app.get("/api/mcp/status")
    async def mcp_status() -> dict[str, Any]:
        statuses = [s.__dict__ for s in lab_mcp.statuses()]
        return {
            "servers": statuses,
            "catalog_size": len(runtime.router.tools),
            "executable_tools": sum(1 for t in runtime.router.tools if t.executable),
            "tools": [t.model_dump() for t in runtime.router.tools],
        }

    @app.post("/api/mcp/route")
    async def mcp_route(body: RoutePlaygroundBody) -> dict[str, Any]:
        mode = "full_dump" if body.mode == "full_dump" else "dynamic_topk"
        res = runtime.router.route(query=body.query, mode=mode, top_k=body.top_k)
        return {"route_plan": res.model_dump()}

    @app.post("/api/mcp/invoke")
    async def mcp_invoke(body: InvokeMcpBody) -> dict[str, Any]:
        if not lab_mcp.has_tool(body.tool_name):
            raise HTTPException(status_code=400, detail=f"Tool '{body.tool_name}' is catalog-only and not mounted on stdio servers")
        t0 = time.perf_counter()
        out = await lab_mcp.call_tool(body.tool_name, body.arguments)
        return {
            "tool_name": body.tool_name,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "output": out,
        }

    @app.get("/api/evals/tasks")
    async def list_eval_tasks() -> dict[str, Any]:
        return {"tasks": [t.model_dump() for t in EVAL_TASKS]}

    @app.post("/api/evals/run")
    async def trigger_eval_suite(body: EvalRunBody) -> dict[str, Any]:
        report = await run_eval_suite(runtime, mode=body.mode, task_ids=body.task_ids)
        return {"report": report.model_dump()}

    @app.get("/api/evals/reports")
    async def list_eval_reports() -> dict[str, Any]:
        reports = store.list_eval_reports(limit=10)
        return {"reports": [r.model_dump() for r in reports]}

    @app.get("/api/benchmarks/latest")
    async def get_latest_benchmarks() -> dict[str, Any]:
        bfile = resolved_data / "benchmarks" / "latest.json"
        if bfile.exists():
            return {"report": json.loads(bfile.read_text(encoding="utf-8")), "cached": True}
        report = await asyncio.to_thread(run_all_offline_benchmarks, True)
        return {"report": report, "cached": False}

    @app.post("/api/benchmarks/run")
    async def run_benchmarks_now() -> dict[str, Any]:
        report = await asyncio.to_thread(run_all_offline_benchmarks, True)
        return {"report": report, "cached": False}

    @app.get("/api/gateway/status")
    async def get_gateway_status() -> dict[str, Any]:
        gw_url = runtime.default_config.gateway_url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                resp = await client.get(f"{gw_url}/gateway/status")
            if resp.status_code == 200:
                return {"online": True, "gateway_url": gw_url, "status": resp.json()}
            return {"online": False, "gateway_url": gw_url, "error": f"HTTP {resp.status_code}"}
        except Exception as exc:
            return {"online": False, "gateway_url": gw_url, "error": f"{type(exc).__name__}: {exc}"}

    @app.post("/api/gateway/probe")
    async def probe_gateway() -> dict[str, Any]:
        gw_url = runtime.default_config.gateway_url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
                # 1. Health check
                h = await client.get(f"{gw_url}/health")
                if h.status_code != 200:
                    return {"online": False, "error": f"Gateway /health returned {h.status_code}"}

                # 2. Fire 8 concurrent requests sharing Idempotency-Key to test Singleflight coalescing
                idem_key = f"probe-{uuid.uuid4().hex[:8]}"
                tasks = [
                    client.get(
                        f"{gw_url}/api/health",
                        headers={"Idempotency-Key": idem_key, "X-Tenant-Id": "studio-probe"},
                    )
                    for _ in range(8)
                ]
                responses = await asyncio.gather(*tasks, return_exceptions=True)
                ok_codes = [r.status_code for r in responses if isinstance(r, httpx.Response)]

                status_resp = await client.get(f"{gw_url}/gateway/status")
                return {
                    "online": True,
                    "gateway_url": gw_url,
                    "probe_requests": len(tasks),
                    "probe_ok_count": sum(1 for c in ok_codes if c == 200),
                    "status": status_resp.json(),
                }
        except Exception as exc:
            return {"online": False, "gateway_url": gw_url, "error": f"{type(exc).__name__}: {exc}"}

    # Serve production frontend static bundle when web/dist exists
    web_dist = get_project_root() / "web" / "dist"
    if web_dist.exists():
        assets_dir = web_dist / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/{full_path:path}")
        async def spa_fallback(full_path: str) -> Any:
            if full_path.startswith(("api/", "wire-testbed/")):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            web_root = web_dist.resolve()
            target = (web_root / full_path).resolve()
            if full_path and target.is_relative_to(web_root) and target.is_file():
                return FileResponse(str(target))
            index_file = web_root / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file))
            return JSONResponse({"detail": "Frontend not built yet"}, status_code=404)

    return app
