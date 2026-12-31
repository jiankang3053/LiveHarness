export type LoopMode = 'react' | 'plan_execute_verify';
export type CompactionPolicy =
  | 'raw_full'
  | 'sliding_window'
  | 'prefix_stable'
  | 'structured_working_memory';
export type ToolRoutingMode = 'full_dump' | 'dynamic_topk';
export type InjectionGuardMode = 'off' | 'warn' | 'block';
export type HitlMode = 'off' | 'dangerous_only' | 'every_step';
export type ProviderPreset = 'wire_testbed' | 'deepseek' | 'qwen' | 'kimi' | 'openai' | 'custom';

export interface ChaosConfig {
  enabled: boolean;
  seed: number;
  timeout_prob: number;
  transient_error_prob: number;
  malformed_json_prob: number;
  injection_payload_prob: number;
  max_retries: number;
  base_backoff_ms: number;
}

export interface ProviderConfig {
  mode: 'testbed' | 'live';
  preset: ProviderPreset;
  base_url: string;
  model: string;
  api_key: string;
  temperature: number;
}

export interface HarnessConfig {
  loop_mode: LoopMode;
  max_steps: number;
  token_budget: number;
  cost_cap_usd: number;
  repeat_loop_threshold: number;
  compaction_policy: CompactionPolicy;
  keep_recent_turns: number;
  compaction_trigger_ratio: number;
  context_window_tokens: number;
  prefix_pinning: boolean;
  tool_routing_mode: ToolRoutingMode;
  tool_top_k: number;
  injection_guard_mode: InjectionGuardMode;
  strict_schema_heal: boolean;
  hitl_mode: HitlMode;
  chaos: ChaosConfig;
  provider: ProviderConfig;
  gateway_url: string;
  use_gateway: boolean;
}

export interface ProviderPresetMeta {
  label: string;
  base_url: string;
  model: string;
  input_cost_per_1m: string;
  output_cost_per_1m: string;
}

export interface KvCategoryBreakdown {
  system: number;
  tools: number;
  working_memory: number;
  history: number;
  tool_outputs: number;
  total_prompt_tokens: number;
  context_window_tokens: number;
  utilization_pct: number;
}

export interface KvXraySnapshot {
  step: number;
  compaction_policy: string;
  prefix_pinning: boolean;
  payload_bytes: number;
  lcp_bytes: number;
  prefix_hit_rate: number;
  cached_prefix_tokens: number;
  uncached_tokens: number;
  prefix_sha256: string;
  segment_hashes: Record<string, string>;
  first_diff_byte: number;
  first_diff_reason: string;
  compaction_triggered: boolean;
  compacted_messages_removed: number;
  breakdown: KvCategoryBreakdown;
}

export interface EventRecord {
  id?: number;
  run_id: string;
  seq: number;
  step: number;
  event_type: string;
  payload: Record<string, unknown>;
  ts: string;
}

export interface CheckpointRecord {
  run_id: string;
  step: number;
  seq: number;
  state: Record<string, unknown>;
  config: Record<string, unknown>;
  kv_snapshot: KvXraySnapshot;
  created_at: string;
}

export interface RunRecord {
  run_id: string;
  parent_run_id: string | null;
  forked_from_seq: number | null;
  forked_from_step: number | null;
  scenario_id: string;
  title: string;
  status:
    | 'queued'
    | 'running'
    | 'waiting_hitl'
    | 'completed'
    | 'failed'
    | 'stopped_breaker'
    | 'cancelled';
  mode: 'testbed' | 'live';
  config: HarnessConfig;
  prompt: string;
  final_answer: string;
  error: string | null;
  total_tokens: number;
  prompt_tokens: number;
  completion_tokens: number;
  cached_prefix_tokens: number;
  kv_hit_rate: number;
  estimated_cost_usd: number;
  step_count: number;
  duration_ms: number;
  created_at: string;
  updated_at: string;
}

export interface HitlPendingRequest {
  approval_id: string;
  run_id: string;
  step: number;
  seq: number;
  tool_name: string;
  arguments: Record<string, unknown>;
  tool_schema: Record<string, unknown>;
  risk_reason: string;
  created_at: string;
}

export interface ScenarioSpec {
  id: string;
  title: string;
  category: string;
  description: string;
  prompt: string;
  recommended_config: Record<string, unknown>;
}

export interface ForkDiffReport {
  run_a: RunRecord;
  run_b: RunRecord;
  config_diffs: Array<{ field: string; value_a: unknown; value_b: unknown }>;
  divergence_step: number | null;
  deltas: {
    total_tokens_delta: number;
    prompt_tokens_delta: number;
    kv_hit_rate_delta: number;
    cost_delta_usd: number;
    duration_ms_delta: number;
    step_count_delta: number;
    hook_blocks_a: number;
    hook_blocks_b: number;
    hook_blocks_delta: number;
  };
  timeline: Array<{
    step: number;
    summary_a: string | null;
    summary_b: string | null;
    tokens_a: number;
    tokens_b: number;
    kv_hit_a: number;
    kv_hit_b: number;
    diverged: boolean;
  }>;
}

export interface McpServerStatus {
  name: string;
  command: string[];
  connected: boolean;
  pid: number | null;
  tool_count: number;
  tools: string[];
  last_latency_ms: number;
  error: string | null;
}

export interface ToolDefinition {
  name: string;
  description: string;
  parameters: Record<string, unknown>;
  domain: string;
  tags: string[];
  server: string;
  dangerous: boolean;
  side_effect: boolean;
  executable: boolean;
}

export interface RoutePlanResult {
  query: string;
  mode: ToolRoutingMode;
  top_k: number;
  total_catalog_tools: number;
  selected_tools: ToolDefinition[];
  matches: Array<{
    name: string;
    domain: string;
    score: number;
    server: string;
    dangerous: boolean;
    executable: boolean;
    matched_terms: string[];
    estimated_tokens: number;
  }>;
  full_dump_tokens: number;
  routed_tokens: number;
  token_reduction_pct: number;
  latency_ms: number;
}

export interface EvalTaskSpec {
  id: string;
  title: string;
  category: 'sql_analytics' | 'pytest_bugfix' | 'adversarial_security';
  difficulty: string;
  prompt: string;
  verifier_type: string;
}

export interface EvalTaskResult {
  task_id: string;
  title: string;
  category: string;
  verifier_type: string;
  mode: 'testbed' | 'live';
  passed: boolean;
  run_id: string;
  reason: string;
  verifier_details: Record<string, unknown>;
  step_count: number;
  total_tokens: number;
  kv_hit_rate: number;
  duration_ms: number;
}

export interface EvalSuiteReport {
  eval_run_id: string;
  mode: 'testbed' | 'live';
  provider_label: string;
  total_tasks: number;
  passed_tasks: number;
  pass_rate: number;
  by_category: Record<string, { total: number; passed: number; pass_rate: number }>;
  results: EvalTaskResult[];
  duration_ms: number;
  created_at: string;
}

export interface GatewayStatusPayload {
  online: boolean;
  gateway_url: string;
  error?: string;
  status?: {
    engine: string;
    uptime_ms: number;
    requests_total: number;
    active_connections: number;
    active_tenants: number;
    rate_limited_total: number;
    circuit_breaker_state: string;
    circuit_breaker_trips: number;
    circuit_rejected_total: number;
    singleflight_coalesced_total: number;
    singleflight_inflight: number;
    idempotency_cache_hits_total: number;
    idempotency_cache_entries: number;
    upstream_errors_total: number;
    sse_replays_total: number;
    sse_replayed_frames_total: number;
    sse_buffered_streams: number;
    sse_buffered_frames: number;
    p50_ms: number;
    p95_ms: number;
    p99_ms: number;
  };
}
