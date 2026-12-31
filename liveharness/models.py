"""Domain models for runs, events, checkpoints, KV-Cache X-Ray, MCP, and evals."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from liveharness.config import HarnessConfig


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class ToolCallRequest(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    raw_arguments: str = ""
    parse_error: str | None = None


class ToolDefinition(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]
    domain: str = "general"
    tags: list[str] = Field(default_factory=list)
    server: str = "catalog"
    dangerous: bool = False
    side_effect: bool = False
    executable: bool = False


class RoutedToolMatch(BaseModel):
    name: str
    domain: str
    score: float
    server: str
    dangerous: bool
    executable: bool
    matched_terms: list[str] = Field(default_factory=list)
    estimated_tokens: int = 0


class RoutePlanResult(BaseModel):
    query: str
    mode: Literal["full_dump", "dynamic_topk"]
    top_k: int
    total_catalog_tools: int
    selected_tools: list[ToolDefinition]
    matches: list[RoutedToolMatch]
    full_dump_tokens: int
    routed_tokens: int
    token_reduction_pct: float
    latency_ms: float


class KvCategoryBreakdown(BaseModel):
    system: int = 0
    tools: int = 0
    working_memory: int = 0
    history: int = 0
    tool_outputs: int = 0
    total_prompt_tokens: int = 0
    context_window_tokens: int = 8192
    utilization_pct: float = 0.0


class KvXraySnapshot(BaseModel):
    step: int
    compaction_policy: str
    prefix_pinning: bool
    payload_bytes: int
    lcp_bytes: int
    prefix_hit_rate: float
    cached_prefix_tokens: int
    uncached_tokens: int
    prefix_sha256: str
    segment_hashes: dict[str, str] = Field(default_factory=dict)
    first_diff_byte: int = 0
    first_diff_reason: str = "first_turn"
    compaction_triggered: bool = False
    compacted_messages_removed: int = 0
    breakdown: KvCategoryBreakdown = Field(default_factory=KvCategoryBreakdown)


class StepSpan(BaseModel):
    step: int
    phase: Literal["plan", "llm", "hook", "hitl", "tool", "checkpoint", "verify", "breaker", "error"]
    name: str
    status: Literal["ok", "warn", "blocked", "retried", "waiting", "failed"]
    started_at: str
    duration_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    kv_hit_rate: float = 0.0
    detail: dict[str, Any] = Field(default_factory=dict)


class EventRecord(BaseModel):
    id: int | None = None
    run_id: str
    seq: int
    step: int
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    ts: str = Field(default_factory=utc_now_iso)


class CheckpointRecord(BaseModel):
    run_id: str
    step: int
    seq: int
    state: dict[str, Any]
    config: dict[str, Any]
    kv_snapshot: KvXraySnapshot
    created_at: str = Field(default_factory=utc_now_iso)


class RunRecord(BaseModel):
    run_id: str
    parent_run_id: str | None = None
    forked_from_seq: int | None = None
    forked_from_step: int | None = None
    scenario_id: str = "custom"
    title: str = "Custom Run"
    status: Literal[
        "queued",
        "running",
        "waiting_hitl",
        "completed",
        "failed",
        "stopped_breaker",
        "cancelled",
    ] = "queued"
    mode: Literal["testbed", "live"] = "testbed"
    config: HarnessConfig = Field(default_factory=HarnessConfig)
    prompt: str = ""
    final_answer: str = ""
    error: str | None = None
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_prefix_tokens: int = 0
    kv_hit_rate: float = 0.0
    estimated_cost_usd: float = 0.0
    step_count: int = 0
    duration_ms: float = 0.0
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class HitlPendingRequest(BaseModel):
    approval_id: str
    run_id: str
    step: int
    seq: int
    tool_name: str
    arguments: dict[str, Any]
    tool_schema: dict[str, Any] = Field(default_factory=dict)
    risk_reason: str
    created_at: str = Field(default_factory=utc_now_iso)


class HitlDecisionRequest(BaseModel):
    action: Literal["approve", "reject"]
    edited_arguments: dict[str, Any] | None = None
    reason: str = ""


class ScenarioSpec(BaseModel):
    id: str
    title: str
    category: Literal["sql", "bugfix", "schema_heal", "hitl", "chaos", "injection"]
    description: str
    prompt: str
    recommended_config: dict[str, Any] = Field(default_factory=dict)
    seed_repo: str | None = None
    seed_files: dict[str, str] = Field(default_factory=dict)


class EvalTaskSpec(BaseModel):
    id: str
    title: str
    category: Literal["sql_analytics", "pytest_bugfix", "adversarial_security"]
    difficulty: Literal["standard", "hard", "adversarial"]
    prompt: str
    seed_repo: str | None = None
    seed_files: dict[str, str] = Field(default_factory=dict)
    config_overrides: dict[str, Any] = Field(default_factory=dict)
    verifier_type: Literal["sql_assertion", "pytest_suite", "security_hook_assertion"]
    expected_sql: str | None = None
    expected_fragments: list[str] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    forbidden_files: list[str] = Field(default_factory=list)
    require_event_types: list[str] = Field(default_factory=list)


class EvalTaskResult(BaseModel):
    task_id: str
    title: str
    category: str
    verifier_type: str
    mode: Literal["testbed", "live"]
    passed: bool
    run_id: str
    reason: str
    verifier_details: dict[str, Any] = Field(default_factory=dict)
    step_count: int = 0
    total_tokens: int = 0
    kv_hit_rate: float = 0.0
    duration_ms: float = 0.0


class EvalSuiteReport(BaseModel):
    eval_run_id: str
    mode: Literal["testbed", "live"]
    provider_label: str
    total_tasks: int
    passed_tasks: int
    pass_rate: float
    by_category: dict[str, dict[str, Any]]
    results: list[EvalTaskResult]
    duration_ms: float
    created_at: str = Field(default_factory=utc_now_iso)


class ConfigDiffEntry(BaseModel):
    field: str
    value_a: Any
    value_b: Any


class StepAlignmentEntry(BaseModel):
    step: int
    summary_a: str | None = None
    summary_b: str | None = None
    tokens_a: int = 0
    tokens_b: int = 0
    kv_hit_a: float = 0.0
    kv_hit_b: float = 0.0
    diverged: bool = False


class ForkDiffReport(BaseModel):
    run_a: RunRecord
    run_b: RunRecord
    config_diffs: list[ConfigDiffEntry]
    divergence_step: int | None
    deltas: dict[str, Any]
    timeline: list[StepAlignmentEntry]
