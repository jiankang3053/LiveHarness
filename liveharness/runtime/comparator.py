"""Controlled A/B Experiment runner and Fork Diff engine."""

from __future__ import annotations

from typing import Any

from liveharness.models import (
    ConfigDiffEntry,
    EventRecord,
    ForkDiffReport,
    StepAlignmentEntry,
)
from liveharness.runtime.engine import AgentRuntime
from liveharness.storage.event_store import EventStore


def _summarize_step(events: list[EventRecord]) -> tuple[str, int, float]:
    tools = [
        e.payload.get("tool", "")
        for e in events
        if e.event_type in ("tool_completed", "tool_virtualized", "injection_blocked")
    ]
    blocks = sum(1 for e in events if e.event_type in ("injection_blocked", "circuit_breaker_tripped"))
    kv = [e.payload.get("prefix_hit_rate", 0.0) for e in events if e.event_type == "kv_xray"]
    toks = sum(
        int(e.payload.get("prompt_tokens", 0)) + int(e.payload.get("completion_tokens", 0))
        for e in events
        if e.event_type == "llm_response"
    )
    parts = []
    if tools:
        parts.append("tools=" + ",".join(tools))
    if blocks:
        parts.append(f"blocks={blocks}")
    if any(e.event_type == "run_completed" for e in events):
        parts.append("completed")
    elif any(e.event_type == "circuit_breaker_tripped" for e in events):
        parts.append("breaker")
    if not parts and events:
        parts.append(events[-1].event_type)
    return " | ".join(parts) if parts else "—", toks, (kv[-1] if kv else 0.0)


def compute_fork_diff(store: EventStore, run_a_id: str, run_b_id: str) -> ForkDiffReport:
    run_a = store.get_run(run_a_id)
    run_b = store.get_run(run_b_id)
    if not run_a or not run_b:
        raise ValueError("Both run_a_id and run_b_id must exist")

    cfg_a = run_a.config.redacted().model_dump()
    cfg_b = run_b.config.redacted().model_dump()
    diffs: list[ConfigDiffEntry] = []

    def _walk(prefix: str, a: Any, b: Any) -> None:
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a.keys()) | set(b.keys())):
                _walk(f"{prefix}.{k}" if prefix else k, a.get(k), b.get(k))
        elif a != b:
            diffs.append(ConfigDiffEntry(field=prefix, value_a=a, value_b=b))

    _walk("", cfg_a, cfg_b)

    ev_a = store.get_events(run_a_id, limit=5000)
    ev_b = store.get_events(run_b_id, limit=5000)

    by_step_a: dict[int, list[EventRecord]] = {}
    by_step_b: dict[int, list[EventRecord]] = {}
    for e in ev_a:
        by_step_a.setdefault(e.step, []).append(e)
    for e in ev_b:
        by_step_b.setdefault(e.step, []).append(e)

    all_steps = sorted(set(by_step_a.keys()) | set(by_step_b.keys()))
    timeline: list[StepAlignmentEntry] = []
    divergence_step: int | None = None
    for s in all_steps:
        if s == 0:
            continue
        sum_a, tok_a, kv_a = _summarize_step(by_step_a.get(s, []))
        sum_b, tok_b, kv_b = _summarize_step(by_step_b.get(s, []))
        diverged = sum_a != sum_b or abs(kv_a - kv_b) > 0.05
        if diverged and divergence_step is None:
            divergence_step = s
        timeline.append(
            StepAlignmentEntry(
                step=s,
                summary_a=sum_a,
                summary_b=sum_b,
                tokens_a=tok_a,
                tokens_b=tok_b,
                kv_hit_a=kv_a,
                kv_hit_b=kv_b,
                diverged=diverged,
            )
        )

    blocks_a = sum(
        1
        for e in ev_a
        if e.event_type == "injection_blocked"
        or (e.event_type == "injection_detected" and e.payload.get("action") == "block")
    )
    blocks_b = sum(
        1
        for e in ev_b
        if e.event_type == "injection_blocked"
        or (e.event_type == "injection_detected" and e.payload.get("action") == "block")
    )

    deltas = {
        "total_tokens_delta": run_b.total_tokens - run_a.total_tokens,
        "prompt_tokens_delta": run_b.prompt_tokens - run_a.prompt_tokens,
        "kv_hit_rate_delta": round(run_b.kv_hit_rate - run_a.kv_hit_rate, 4),
        "cost_delta_usd": round(run_b.estimated_cost_usd - run_a.estimated_cost_usd, 6),
        "duration_ms_delta": round(run_b.duration_ms - run_a.duration_ms, 2),
        "step_count_delta": run_b.step_count - run_a.step_count,
        "hook_blocks_a": blocks_a,
        "hook_blocks_b": blocks_b,
        "hook_blocks_delta": blocks_b - blocks_a,
    }

    return ForkDiffReport(
        run_a=run_a,
        run_b=run_b,
        config_diffs=diffs,
        divergence_step=divergence_step,
        deltas=deltas,
        timeline=timeline,
    )


async def run_controlled_ab_experiment(
    runtime: AgentRuntime,
    prompt: str,
    scenario_id: str,
    title: str,
    config_a: dict[str, Any],
    config_b: dict[str, Any],
    seed_repo: str | None = None,
    seed_files: dict[str, str] | None = None,
) -> ForkDiffReport:
    run_a = await runtime.start_run(
        prompt=prompt,
        scenario_id=scenario_id,
        title=f"{title} [Arm A]",
        config_overrides=config_a,
        seed_repo=seed_repo,
        seed_files=seed_files,
        wait=True,
    )
    run_b = await runtime.start_run(
        prompt=prompt,
        scenario_id=scenario_id,
        title=f"{title} [Arm B]",
        config_overrides=config_b,
        seed_repo=seed_repo,
        seed_files=seed_files,
        wait=True,
    )
    return compute_fork_diff(runtime.store, run_a.run_id, run_b.run_id)
