import type {
  EvalSuiteReport,
  EvalTaskSpec,
  ForkDiffReport,
  GatewayStatusPayload,
  HarnessConfig,
  HitlPendingRequest,
  McpServerStatus,
  ProviderConfig,
  ProviderPresetMeta,
  RoutePlanResult,
  RunRecord,
  ScenarioSpec,
  ToolDefinition,
  EventRecord,
  CheckpointRecord,
} from './types';

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!resp.ok) {
    const txt = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${txt}`);
  }
  return (await resp.json()) as T;
}

export const api = {
  health: () =>
    jsonFetch<{ status: string; version: string; mode: 'testbed' | 'live'; mcp_servers_online: number }>(
      '/api/health',
    ),

  getDefaults: () =>
    jsonFetch<{
      config: HarnessConfig;
      presets: Record<string, ProviderPresetMeta>;
      is_wire_testbed: boolean;
    }>('/api/config/defaults'),

  updateDefaults: (patch: Record<string, unknown>) =>
    jsonFetch<{ config: HarnessConfig; is_wire_testbed: boolean }>('/api/config/defaults', {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),

  testProvider: (provider: ProviderConfig) =>
    jsonFetch<{ ok: boolean; mode: string; message: string; latency_ms?: number }>(
      '/api/provider/test',
      {
        method: 'POST',
        body: JSON.stringify(provider),
      },
    ),

  listScenarios: () => jsonFetch<{ scenarios: ScenarioSpec[] }>('/api/scenarios'),

  listRuns: (limit = 40) => jsonFetch<{ runs: RunRecord[] }>(`/api/runs?limit=${limit}`),

  startRun: (body: {
    prompt?: string;
    scenario_id: string;
    title?: string;
    config_overrides?: Record<string, unknown>;
    wait?: boolean;
  }) =>
    jsonFetch<{ run: RunRecord }>('/api/runs', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  getRun: (runId: string) =>
    jsonFetch<{
      run: RunRecord;
      events: EventRecord[];
      checkpoints: CheckpointRecord[];
      pending_hitl: HitlPendingRequest[];
    }>(`/api/runs/${encodeURIComponent(runId)}`),

  patchRunConfig: (runId: string, patch: Record<string, unknown>) =>
    jsonFetch<{ config: HarnessConfig }>(`/api/runs/${encodeURIComponent(runId)}/config`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),

  cancelRun: (runId: string) =>
    jsonFetch<{ cancelled: boolean }>(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
      method: 'POST',
    }),

  forkRun: (
    runId: string,
    body: {
      from_step: number;
      config_overrides?: Record<string, unknown>;
      title?: string;
      wait?: boolean;
    },
  ) =>
    jsonFetch<{ run: RunRecord }>(`/api/runs/${encodeURIComponent(runId)}/fork`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  resolveHitl: (
    runId: string,
    approvalId: string,
    body: { action: 'approve' | 'reject'; edited_arguments?: Record<string, unknown>; reason?: string },
  ) =>
    jsonFetch<{ resolved: boolean }>(
      `/api/runs/${encodeURIComponent(runId)}/hitl/${encodeURIComponent(approvalId)}`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),

  compareRuns: (runA: string, runB: string) =>
    jsonFetch<{ report: ForkDiffReport }>(
      `/api/compare?run_a=${encodeURIComponent(runA)}&run_b=${encodeURIComponent(runB)}`,
    ),

  runAbExperiment: (body: {
    scenario_id: string;
    prompt?: string;
    title: string;
    config_a: Record<string, unknown>;
    config_b: Record<string, unknown>;
  }) =>
    jsonFetch<{ report: ForkDiffReport }>('/api/experiments/ab', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  getMcpStatus: () =>
    jsonFetch<{
      servers: McpServerStatus[];
      catalog_size: number;
      executable_tools: number;
      tools: ToolDefinition[];
    }>('/api/mcp/status'),

  routeMcpTools: (body: { query: string; mode: string; top_k: number }) =>
    jsonFetch<{ route_plan: RoutePlanResult }>('/api/mcp/route', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  invokeMcpTool: (body: { tool_name: string; arguments: Record<string, unknown> }) =>
    jsonFetch<{ tool_name: string; latency_ms: number; output: Record<string, unknown> }>(
      '/api/mcp/invoke',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),

  listEvalTasks: () => jsonFetch<{ tasks: EvalTaskSpec[] }>('/api/evals/tasks'),

  runEvals: (body: { mode: string; task_ids?: string[] }) =>
    jsonFetch<{ report: EvalSuiteReport }>('/api/evals/run', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  listEvalReports: () => jsonFetch<{ reports: EvalSuiteReport[] }>('/api/evals/reports'),

  getLatestBenchmarks: () =>
    jsonFetch<{ report: Record<string, unknown>; cached: boolean }>('/api/benchmarks/latest'),

  runBenchmarks: () =>
    jsonFetch<{ report: Record<string, unknown>; cached: boolean }>('/api/benchmarks/run', {
      method: 'POST',
    }),

  getGatewayStatus: () => jsonFetch<GatewayStatusPayload>('/api/gateway/status'),

  probeGateway: () =>
    jsonFetch<
      GatewayStatusPayload & { probe_requests?: number; probe_ok_count?: number }
    >('/api/gateway/probe', { method: 'POST' }),
};
