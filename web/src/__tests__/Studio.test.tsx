import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';
import App from '../App';
import { ProviderModal } from '../components/ProviderModal';
import { HitlDrawer } from '../components/HitlDrawer';
import { KvXrayBar } from '../components/KvXrayBar';
import { ExecutionDag } from '../components/ExecutionDag';
import { GatewayView } from '../components/GatewayView';
import type { CheckpointRecord, EventRecord, KvXraySnapshot, RunRecord } from '../types';

describe('LiveHarness Studio UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/config/defaults')) {
          return new Response(
            JSON.stringify({
              config: {
                loop_mode: 'react',
                max_steps: 12,
                token_budget: 32000,
                cost_cap_usd: 1.0,
                repeat_loop_threshold: 3,
                compaction_policy: 'prefix_stable',
                keep_recent_turns: 4,
                compaction_trigger_ratio: 0.65,
                context_window_tokens: 8192,
                prefix_pinning: true,
                tool_routing_mode: 'dynamic_topk',
                tool_top_k: 6,
                injection_guard_mode: 'block',
                strict_schema_heal: true,
                hitl_mode: 'dangerous_only',
                chaos: {
                  enabled: false,
                  seed: 42,
                  timeout_prob: 0,
                  transient_error_prob: 0,
                  malformed_json_prob: 0,
                  injection_payload_prob: 0,
                  max_retries: 2,
                  base_backoff_ms: 40,
                },
                provider: {
                  mode: 'testbed',
                  preset: 'wire_testbed',
                  base_url: 'local://wire-testbed/v1',
                  model: 'liveharness-wire-v1',
                  api_key: '',
                  temperature: 0,
                },
                gateway_url: 'http://127.0.0.1:8088',
                use_gateway: false,
              },
              presets: {
                wire_testbed: { label: 'LOCAL WIRE TESTBED', base_url: 'local://wire-testbed/v1', model: 'liveharness-wire-v1', input_cost_per_1m: '0', output_cost_per_1m: '0' },
                deepseek: { label: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', input_cost_per_1m: '0.27', output_cost_per_1m: '1.10' },
              },
              is_wire_testbed: true,
            }),
            { status: 200 },
          );
        }
        if (url.includes('/api/gateway/status')) {
          return new Response(JSON.stringify({ online: false, gateway_url: 'http://127.0.0.1:8088' }), { status: 200 });
        }
        if (url.includes('/api/scenarios')) {
          return new Response(JSON.stringify({ scenarios: [] }), { status: 200 });
        }
        if (url.includes('/api/runs')) {
          return new Response(JSON.stringify({ runs: [] }), { status: 200 });
        }
        if (url.includes('/api/mcp/status')) {
          return new Response(JSON.stringify({ servers: [], catalog_size: 64, executable_tools: 12, tools: [] }), { status: 200 });
        }
        if (url.includes('/api/mcp/route')) {
          return new Response(
            JSON.stringify({
              route_plan: {
                query: 'sql',
                mode: 'dynamic_topk',
                top_k: 6,
                total_catalog_tools: 64,
                selected_tools: [],
                matches: [],
                full_dump_tokens: 5734,
                routed_tokens: 543,
                token_reduction_pct: 90.52,
                latency_ms: 0.1,
              },
            }),
            { status: 200 },
          );
        }
        if (url.includes('/api/evals/tasks')) {
          return new Response(JSON.stringify({ tasks: [] }), { status: 200 });
        }
        if (url.includes('/api/evals/reports')) {
          return new Response(JSON.stringify({ reports: [] }), { status: 200 });
        }
        if (url.includes('/api/benchmarks/latest')) {
          return new Response(JSON.stringify({ report: {}, cached: true }), { status: 200 });
        }
        return new Response(JSON.stringify({}), { status: 200 });
      }),
    );
  });

  it('renders top bar, wire-testbed badge, and switches all 5 tabs cleanly', async () => {
    render(<App />);
    expect(await screen.findByText('LOCAL WIRE TESTBED (Zero-Key)')).toBeInTheDocument();

    fireEvent.click(screen.getByText('A/B Fork Comparator'));
    expect(await screen.findByText('1-Click Controlled A/B Experiments')).toBeInTheDocument();

    fireEvent.click(screen.getByText('MCP & Tool Router Lab'));
    expect(await screen.findByText(/64-Tool Dynamic MCP Router Playground/)).toBeInTheDocument();

    fireEvent.click(screen.getByText('Eval & Verifier Arena'));
    expect(await screen.findByText(/15-Task Objective Verifier Arena/)).toBeInTheDocument();

    fireEvent.click(screen.getByText('Java 17 NIO Gateway'));
    expect(await screen.findByText(/Optional JDK 17 Non-Blocking NIO Gateway Sidecar/)).toBeInTheDocument();
  });

  it('renders KvXrayBar with SHA256 prefix hash and token breakdown', () => {
    const snap: KvXraySnapshot = {
      step: 3,
      compaction_policy: 'prefix_stable',
      prefix_pinning: true,
      payload_bytes: 4000,
      lcp_bytes: 3400,
      prefix_hit_rate: 0.85,
      cached_prefix_tokens: 850,
      uncached_tokens: 150,
      prefix_sha256: 'deadbeef12345678',
      segment_hashes: {},
      first_diff_byte: 3400,
      first_diff_reason: 'append_only_prefix_hit',
      compaction_triggered: false,
      compacted_messages_removed: 0,
      breakdown: {
        system: 80,
        tools: 540,
        working_memory: 0,
        history: 220,
        tool_outputs: 160,
        total_prompt_tokens: 1000,
        context_window_tokens: 8192,
        utilization_pct: 12.2,
      },
    };
    render(<KvXrayBar snapshots={[snap]} selectedStep={3} onSelectStep={() => {}} />);
    expect(screen.getByText('SHA256:deadbeef12345678')).toBeInTheDocument();
    expect(screen.getByText('KV Hit: 85.0%')).toBeInTheDocument();
  });

  it('validates JSON edits in HitlDrawer and disables Approve with Edits on invalid JSON', async () => {
    const onResolved = vi.fn();
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ resolved: true }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    render(
      <HitlDrawer
        requests={[
          {
            approval_id: 'hitl_abc',
            run_id: 'run_1',
            step: 2,
            seq: 9,
            tool_name: 'ops_trigger_rollback',
            arguments: { service: 'auth-edge', target_version: 'v2.4.0' },
            tool_schema: {},
            risk_reason: 'Dangerous side effect',
            created_at: '2026-12-30T00:00:00Z',
          },
        ]}
        onResolved={onResolved}
      />,
    );

    const editor = screen.getByLabelText('HITL JSON Arguments Editor');
    fireEvent.change(editor, { target: { value: '{bad json' } });
    expect(screen.getByText('Approve with Edits').closest('button')).toBeDisabled();

    fireEvent.change(editor, {
      target: { value: '{"service": "auth-edge", "target_version": "v2.3.9"}' },
    });
    const editApproveBtn = screen.getByText('Approve with Edits').closest('button')!;
    expect(editApproveBtn).not.toBeDisabled();
    fireEvent.click(editApproveBtn);

    await waitFor(() => expect(onResolved).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/runs/run_1/hitl/hitl_abc',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('supports clicking a step in ExecutionDag and invoking Fork from Step N', () => {
    const onFork = vi.fn();
    const run = {
      run_id: 'run_demo_1',
      parent_run_id: null,
      forked_from_seq: null,
      forked_from_step: null,
      scenario_id: 'sql',
      title: 'SQL',
      status: 'completed',
      mode: 'testbed',
      config: {} as RunRecord['config'],
      prompt: 'test',
      final_answer: 'done',
      error: null,
      total_tokens: 500,
      prompt_tokens: 400,
      completion_tokens: 100,
      cached_prefix_tokens: 200,
      kv_hit_rate: 0.75,
      estimated_cost_usd: 0,
      step_count: 1,
      duration_ms: 100,
      created_at: '',
      updated_at: '',
    } satisfies RunRecord;

    const events: EventRecord[] = [
      { run_id: 'run_demo_1', seq: 1, step: 1, event_type: 'tool_completed', payload: { tool: 'sql_list_tables' }, ts: '' },
      { run_id: 'run_demo_1', seq: 2, step: 1, event_type: 'kv_xray', payload: { prefix_hit_rate: 0.75 }, ts: '' },
    ];
    const checkpoints: CheckpointRecord[] = [
      { run_id: 'run_demo_1', step: 1, seq: 2, state: {}, config: {}, kv_snapshot: {} as KvXraySnapshot, created_at: '' },
    ];

    render(
      <ExecutionDag
        run={run}
        events={events}
        checkpoints={checkpoints}
        selectedStep={1}
        onSelectStep={() => {}}
        onForkFromStep={onFork}
      />,
    );

    fireEvent.click(screen.getByText(/Fork from Step 1/));
    expect(onFork).toHaveBeenCalledWith(1);
  });

  it('resets ProviderModal draft cleanly after Cancel and reopen', () => {
    const { rerender } = render(
      <ProviderModal
        open={true}
        provider={{
          mode: 'testbed',
          preset: 'wire_testbed',
          base_url: 'local://wire-testbed/v1',
          model: 'liveharness-wire-v1',
          api_key: '',
          temperature: 0,
        }}
        presets={{}}
        onClose={() => {}}
        onSave={async () => {}}
      />,
    );

    const modeSelect = screen.getByDisplayValue('LOCAL WIRE TESTBED (Zero-Key)');
    fireEvent.change(modeSelect, { target: { value: 'live' } });
    expect(screen.getByDisplayValue('LIVE LLM API (BYOK)')).toBeInTheDocument();

    // Simulate closing and reopening with original prop
    rerender(
      <ProviderModal
        open={false}
        provider={{
          mode: 'testbed',
          preset: 'wire_testbed',
          base_url: 'local://wire-testbed/v1',
          model: 'liveharness-wire-v1',
          api_key: '',
          temperature: 0,
        }}
        presets={{}}
        onClose={() => {}}
        onSave={async () => {}}
      />,
    );
    rerender(
      <ProviderModal
        open={true}
        provider={{
          mode: 'testbed',
          preset: 'wire_testbed',
          base_url: 'local://wire-testbed/v1',
          model: 'liveharness-wire-v1',
          api_key: '',
          temperature: 0,
        }}
        presets={{}}
        onClose={() => {}}
        onSave={async () => {}}
      />,
    );
    expect(screen.getByDisplayValue('LOCAL WIRE TESTBED (Zero-Key)')).toBeInTheDocument();
  });

  it('renders GatewayView online metrics with compact latency and visible Quick-Start CLI card', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/gateway/status')) {
          return new Response(
            JSON.stringify({
              online: true,
              gateway_url: 'http://127.0.0.1:8088',
              status: {
                engine: 'JDK17_NIO_SELECTOR',
                uptime_ms: 1234,
                requests_total: 42,
                active_connections: 1,
                active_tenants: 2,
                rate_limited_total: 0,
                circuit_breaker_state: 'CLOSED',
                circuit_breaker_trips: 0,
                circuit_rejected_total: 0,
                singleflight_coalesced_total: 7,
                singleflight_inflight: 0,
                idempotency_cache_hits_total: 3,
                idempotency_cache_entries: 1,
                upstream_errors_total: 0,
                sse_replays_total: 1,
                sse_replayed_frames_total: 6,
                sse_buffered_streams: 1,
                sse_buffered_frames: 10,
                p50_ms: 152.265,
                p95_ms: 197.639,
                p99_ms: 197.639,
              },
            }),
            { status: 200 },
          );
        }
        return new Response(JSON.stringify({}), { status: 200 });
      }),
    );

    render(<GatewayView />);
    expect(await screen.findByText('ONLINE (JDK17 NIO)')).toBeInTheDocument();
    expect(screen.getByText('152.3 / 197.6 / 197.6 ms')).toBeInTheDocument();
    expect(screen.getByText('Gateway Sidecar Quick-Start (Windows PowerShell)')).toBeInTheDocument();
  });

  it('handles 4-digit latency and backend fetch failure gracefully in GatewayView', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/gateway/status')) {
          return new Response(
            JSON.stringify({
              online: true,
              gateway_url: 'http://127.0.0.1:8088',
              status: {
                engine: 'JDK17_NIO_SELECTOR',
                uptime_ms: 9000,
                requests_total: 200,
                active_connections: 2,
                active_tenants: 4,
                rate_limited_total: 1,
                circuit_breaker_state: 'CLOSED',
                circuit_breaker_trips: 0,
                circuit_rejected_total: 0,
                singleflight_coalesced_total: 19,
                singleflight_inflight: 0,
                idempotency_cache_hits_total: 4,
                idempotency_cache_entries: 2,
                upstream_errors_total: 0,
                sse_replays_total: 1,
                sse_replayed_frames_total: 6,
                sse_buffered_streams: 1,
                sse_buffered_frames: 10,
                p50_ms: 1152.265,
                p95_ms: 1197.639,
                p99_ms: 2497.639,
              },
            }),
            { status: 200 },
          );
        }
        return new Response(JSON.stringify({}), { status: 200 });
      }),
    );

    const { unmount } = render(<GatewayView />);
    expect(await screen.findByText('1152.3 / 1197.6 / 2497.6 ms')).toBeInTheDocument();
    unmount();

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('backend unreachable');
      }),
    );
    render(<GatewayView />);
    expect(await screen.findByText('STANDBY / NOT STARTED')).toBeInTheDocument();
    expect(screen.getByText('Gateway Sidecar Quick-Start (Windows PowerShell)')).toBeInTheDocument();
  });
});
