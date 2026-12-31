import { useEffect, useMemo, useRef, useState } from 'react';
import { Play, Square, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type {
  CheckpointRecord,
  EventRecord,
  HarnessConfig,
  HitlPendingRequest,
  KvXraySnapshot,
  RunRecord,
  ScenarioSpec,
} from '../types';
import { ControlRail } from './ControlRail';
import { ExecutionDag } from './ExecutionDag';
import { HitlDrawer } from './HitlDrawer';
import { KvXrayBar } from './KvXrayBar';
import { SseTerminal } from './SseTerminal';

interface FlightControlViewProps {
  defaultConfig: HarnessConfig;
  onPatchConfig: (runId: string | null, patch: Record<string, unknown>) => Promise<HarnessConfig>;
}

const BASE_SCENARIO_KNOBS = {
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
};

function extractHarnessOverrides(cfg: HarnessConfig): Record<string, unknown> {
  return {
    loop_mode: cfg.loop_mode,
    max_steps: cfg.max_steps,
    token_budget: cfg.token_budget,
    cost_cap_usd: cfg.cost_cap_usd,
    repeat_loop_threshold: cfg.repeat_loop_threshold,
    compaction_policy: cfg.compaction_policy,
    keep_recent_turns: cfg.keep_recent_turns,
    compaction_trigger_ratio: cfg.compaction_trigger_ratio,
    context_window_tokens: cfg.context_window_tokens,
    prefix_pinning: cfg.prefix_pinning,
    tool_routing_mode: cfg.tool_routing_mode,
    tool_top_k: cfg.tool_top_k,
    injection_guard_mode: cfg.injection_guard_mode,
    strict_schema_heal: cfg.strict_schema_heal,
    hitl_mode: cfg.hitl_mode,
    chaos: cfg.chaos,
    use_gateway: cfg.use_gateway,
  };
}

export function FlightControlView({ defaultConfig, onPatchConfig }: FlightControlViewProps) {
  const [scenarios, setScenarios] = useState<ScenarioSpec[]>([]);
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>('sql_revenue_investigation');
  const [customPrompt, setCustomPrompt] = useState<string>('');
  const [activeRun, setActiveRun] = useState<RunRecord | null>(null);
  const [events, setEvents] = useState<EventRecord[]>([]);
  const [checkpoints, setCheckpoints] = useState<CheckpointRecord[]>([]);
  const [pendingHitl, setPendingHitl] = useState<HitlPendingRequest[]>([]);
  const [selectedStep, setSelectedStep] = useState<number | null>(null);
  const [launching, setLaunching] = useState(false);
  const [sseConnected, setSseConnected] = useState(false);
  const esRef = useRef<EventSource | null>(null);

  const loadMetadata = async () => {
    const [scRes, runsRes] = await Promise.all([api.listScenarios(), api.listRuns(30)]);
    setScenarios(scRes.scenarios);
    setRuns(runsRes.runs);
    if (!customPrompt && scRes.scenarios.length > 0) {
      setCustomPrompt(scRes.scenarios[0].prompt);
    }
    if (!activeRun && runsRes.runs.length > 0) {
      await loadRunDetail(runsRes.runs[0].run_id);
    }
  };

  const loadRunDetail = async (runId: string) => {
    const detail = await api.getRun(runId);
    setActiveRun(detail.run);
    setEvents(detail.events);
    setCheckpoints(detail.checkpoints);
    setPendingHitl(detail.pending_hitl);
    setSelectedStep(detail.checkpoints.length > 0 ? detail.checkpoints[detail.checkpoints.length - 1].step : null);
    connectSseIfActive(detail.run);
  };

  const connectSseIfActive = (run: RunRecord) => {
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
    if (['completed', 'failed', 'stopped_breaker', 'cancelled'].includes(run.status)) {
      setSseConnected(false);
      return;
    }
    const es = new EventSource(`/api/runs/${encodeURIComponent(run.run_id)}/events`);
    esRef.current = es;
    setSseConnected(true);

    const knownEvents = [
      'run_started',
      'plan_created',
      'tools_routed',
      'kv_xray',
      'llm_token',
      'llm_response',
      'hook_decision',
      'injection_detected',
      'injection_blocked',
      'hitl_waiting',
      'hitl_resolved',
      'tool_started',
      'tool_completed',
      'tool_virtualized',
      'chaos_fault_injected',
      'chaos_retry',
      'checkpoint_saved',
      'plan_step_updated',
      'verify_completed',
      'circuit_breaker_tripped',
      'config_updated',
      'run_completed',
      'run_failed',
      'run_cancelled',
    ];

    const onEvent = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as EventRecord;
        setEvents((prev) => {
          if (prev.some((x) => x.seq === parsed.seq)) return prev;
          return [...prev, parsed];
        });
        if (parsed.event_type === 'hitl_waiting') {
          setPendingHitl([parsed.payload as unknown as HitlPendingRequest]);
        } else if (parsed.event_type === 'hitl_resolved') {
          setPendingHitl([]);
        } else if (parsed.event_type === 'config_updated' && parsed.payload.config) {
          setActiveRun((prev) =>
            prev && prev.run_id === run.run_id
              ? { ...prev, config: parsed.payload.config as HarnessConfig }
              : prev,
          );
        } else if (
          ['checkpoint_saved', 'run_completed', 'run_failed', 'run_cancelled', 'circuit_breaker_tripped'].includes(
            parsed.event_type,
          )
        ) {
          void api.getRun(run.run_id).then((d) => {
            setActiveRun(d.run);
            setCheckpoints(d.checkpoints);
            setPendingHitl(d.pending_hitl);
            void api.listRuns(30).then((r) => setRuns(r.runs));
          });
        }
      } catch {
        // ignore parse errors on keepalive
      }
    };

    for (const evType of knownEvents) {
      es.addEventListener(evType, onEvent as EventListener);
    }
    es.addEventListener('stream_end', () => {
      setSseConnected(false);
      es.close();
      void api.getRun(run.run_id).then((d) => {
        setActiveRun(d.run);
        setEvents(d.events);
        setCheckpoints(d.checkpoints);
        setPendingHitl(d.pending_hitl);
      });
      void api.listRuns(30).then((r) => setRuns(r.runs));
    });
    es.onerror = () => {
      setSseConnected(false);
    };
  };

  useEffect(() => {
    void loadMetadata();
    return () => {
      if (esRef.current) esRef.current.close();
    };
  }, []);

  const handleScenarioChange = (id: string) => {
    setSelectedScenarioId(id);
    const sc = scenarios.find((s) => s.id === id);
    if (sc) {
      setCustomPrompt(sc.prompt);
      const rec = sc.recommended_config ?? {};
      const recChaos = (rec.chaos as Record<string, unknown> | undefined) ?? {};
      const nextKnobs = {
        ...BASE_SCENARIO_KNOBS,
        ...rec,
        chaos: {
          ...BASE_SCENARIO_KNOBS.chaos,
          ...recChaos,
        },
      };
      void onPatchConfig(null, nextKnobs);
    }
  };

  const handleLaunch = async () => {
    setLaunching(true);
    try {
      const sc = scenarios.find((s) => s.id === selectedScenarioId);
      const res = await api.startRun({
        scenario_id: selectedScenarioId,
        prompt: customPrompt.trim() || sc?.prompt,
        title: sc?.title,
        config_overrides: extractHarnessOverrides(defaultConfig),
      });
      setEvents([]);
      setCheckpoints([]);
      setPendingHitl([]);
      setSelectedStep(null);
      setActiveRun(res.run);
      connectSseIfActive(res.run);
      const runsRes = await api.listRuns(30);
      setRuns(runsRes.runs);
    } finally {
      setLaunching(false);
    }
  };

  const handleStop = async () => {
    if (!activeRun) return;
    await api.cancelRun(activeRun.run_id);
  };

  const handleFork = async (step: number) => {
    if (!activeRun) return;
    const res = await api.forkRun(activeRun.run_id, {
      from_step: step,
      config_overrides: extractHarnessOverrides(defaultConfig),
    });
    const detail = await api.getRun(res.run.run_id);
    setActiveRun(detail.run);
    setEvents(detail.events);
    setCheckpoints(detail.checkpoints);
    setPendingHitl(detail.pending_hitl);
    connectSseIfActive(detail.run);
    const runsRes = await api.listRuns(30);
    setRuns(runsRes.runs);
  };

  const kvSnapshots = useMemo<KvXraySnapshot[]>(() => {
    return events
      .filter((e) => e.event_type === 'kv_xray')
      .map((e) => e.payload as unknown as KvXraySnapshot);
  }, [events]);

  const lastCursorSeq = events.length > 0 ? events[events.length - 1].seq : 0;
  const activeConfig = activeRun?.config ?? defaultConfig;
  const isLiveRunning = activeRun ? ['running', 'waiting_hitl', 'queued'].includes(activeRun.status) : false;

  return (
    <div className="flex flex-col gap-3">
      {/* Top Scenario Launcher & Run Metrics */}
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <select
            aria-label="Select Scenario"
            value={selectedScenarioId}
            onChange={(e) => handleScenarioChange(e.target.value)}
            className="min-w-0 max-w-full rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 text-xs font-medium text-slate-100 focus:border-cyan-400 focus:outline-none"
          >
            {scenarios.map((s) => (
              <option key={s.id} value={s.id}>
                [{s.category.toUpperCase()}] {s.title}
              </option>
            ))}
            <option value="custom">Custom Prompt</option>
          </select>

          <input
            type="text"
            aria-label="Agent Prompt"
            value={customPrompt}
            onChange={(e) => setCustomPrompt(e.target.value)}
            placeholder="Enter agent task prompt..."
            className="min-w-0 w-full flex-1 rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none sm:min-w-64 sm:w-auto"
          />

          <button
            type="button"
            disabled={launching}
            onClick={handleLaunch}
            className="flex items-center gap-1.5 rounded-lg bg-cyan-500 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:bg-cyan-400 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5 fill-current" />
            {launching ? 'Starting...' : 'Launch Run'}
          </button>

          {isLiveRunning && (
            <button
              type="button"
              onClick={handleStop}
              className="flex items-center gap-1.5 rounded-lg border border-rose-500/60 bg-rose-500/15 px-3 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/25"
            >
              <Square className="h-3.5 w-3.5 fill-current" /> Stop
            </button>
          )}

          <select
            aria-label="Recent Runs"
            value={activeRun?.run_id ?? ''}
            onChange={(e) => e.target.value && void loadRunDetail(e.target.value)}
            className="min-w-0 max-w-full rounded-lg border border-slate-700 bg-[#151C2C] px-2.5 py-2 font-mono text-xs text-slate-300 sm:max-w-xs"
          >
            <option value="">Recent runs ({runs.length})</option>
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.run_id.slice(-6)} · {r.status} · {r.title.slice(0, 32)}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => activeRun && void loadRunDetail(activeRun.run_id)}
            title="Refresh run telemetry"
            className="rounded-lg border border-slate-700 bg-[#151C2C] p-2 text-slate-300 hover:text-cyan-300"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>

        {activeRun && (
          <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-slate-800/80 pt-2.5 font-mono text-[11px]">
            <span
              className={`rounded-full px-2.5 py-0.5 font-semibold uppercase ${
                activeRun.status === 'completed'
                  ? 'bg-emerald-500/15 text-emerald-300'
                  : activeRun.status === 'waiting_hitl'
                    ? 'bg-amber-500/20 text-amber-300'
                    : activeRun.status === 'running'
                      ? 'bg-cyan-500/15 text-cyan-300'
                      : 'bg-rose-500/15 text-rose-300'
              }`}
            >
              {activeRun.status}
            </span>
            <span className="text-slate-400">
              Mode:{' '}
              <strong className={activeRun.mode === 'testbed' ? 'text-amber-300' : 'text-emerald-300'}>
                {activeRun.mode === 'testbed' ? 'WIRE TESTBED' : 'LIVE LLM'}
              </strong>
            </span>
            <span className="text-slate-400">
              Steps: <strong className="text-slate-100">{activeRun.step_count}</strong>
            </span>
            <span className="text-slate-400">
              Tokens: <strong className="text-slate-100">{activeRun.total_tokens}</strong>
            </span>
            <span className="text-slate-400">
              Avg KV Hit:{' '}
              <strong className="text-cyan-300">{(activeRun.kv_hit_rate * 100).toFixed(1)}%</strong>
            </span>
            <span className="text-slate-400">
              Latency: <strong className="text-slate-100">{activeRun.duration_ms.toFixed(0)} ms</strong>
            </span>
          </div>
        )}
      </div>

      {/* Main Split: Left Execution Area + Right Live Control Rail */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="flex min-w-0 flex-col gap-3 xl:col-span-9">
          <HitlDrawer
            requests={pendingHitl}
            onResolved={() => activeRun && void loadRunDetail(activeRun.run_id)}
          />
          <ExecutionDag
            run={activeRun}
            events={events}
            checkpoints={checkpoints}
            selectedStep={selectedStep}
            onSelectStep={setSelectedStep}
            onForkFromStep={(s) => void handleFork(s)}
          />
          <SseTerminal
            run={activeRun}
            events={events}
            lastCursorSeq={lastCursorSeq}
            sseConnected={sseConnected}
          />
        </div>

        <div className="min-w-0 xl:col-span-3">
          <ControlRail
            config={isLiveRunning ? activeConfig : defaultConfig}
            activeRunId={isLiveRunning && activeRun ? activeRun.run_id : null}
            onPatch={(patch) => {
              const targetRunId = isLiveRunning && activeRun ? activeRun.run_id : null;
              void onPatchConfig(targetRunId, patch).then((updatedCfg) => {
                if (targetRunId) {
                  setActiveRun((prev) =>
                    prev && prev.run_id === targetRunId ? { ...prev, config: updatedCfg } : prev,
                  );
                }
              });
            }}
          />
        </div>
      </div>

      {/* Bottom Context Window X-Ray & KV-Cache Prefix Meter */}
      <KvXrayBar
        snapshots={kvSnapshots}
        selectedStep={selectedStep}
        onSelectStep={setSelectedStep}
      />
    </div>
  );
}
