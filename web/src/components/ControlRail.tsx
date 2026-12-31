import { Sliders, Shield, Cpu, Layers, Zap, AlertTriangle } from 'lucide-react';
import type {
  CompactionPolicy,
  HarnessConfig,
  HitlMode,
  InjectionGuardMode,
  LoopMode,
  ToolRoutingMode,
} from '../types';

interface ControlRailProps {
  config: HarnessConfig;
  activeRunId: string | null;
  onPatch: (patch: Record<string, unknown>) => void;
}

export function ControlRail({ config, activeRunId, onPatch }: ControlRailProps) {
  const updateChaos = (patch: Record<string, unknown>) => {
    onPatch({ chaos: { ...config.chaos, ...patch } });
  };

  return (
    <aside
      aria-label="Live Harness Control Rail"
      className="flex h-full flex-col gap-3 overflow-y-auto rounded-xl border border-slate-800 bg-[#0F141F] p-3.5"
    >
      <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
        <div className="flex items-center gap-2">
          <Sliders className="h-4 w-4 text-cyan-400" />
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
            Live Control Rail
          </h3>
        </div>
        <span className="rounded bg-cyan-500/10 px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">
          {activeRunId ? 'LIVE PATCH' : 'DEFAULTS'}
        </span>
      </div>

      {/* Loop & Circuit Breakers */}
      <section className="space-y-2.5 rounded-lg border border-slate-800/80 bg-[#131926] p-2.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
          <Cpu className="h-3.5 w-3.5 text-violet-400" /> Loop & Circuit Breakers
        </div>

        <div className="grid grid-cols-2 gap-1.5">
          {(['react', 'plan_execute_verify'] as LoopMode[]).map((mode) => (
            <button
              key={mode}
              type="button"
              onClick={() => onPatch({ loop_mode: mode })}
              className={`rounded border px-2 py-1.5 text-[11px] font-medium transition ${
                config.loop_mode === mode
                  ? 'border-violet-400/70 bg-violet-500/15 text-violet-200'
                  : 'border-slate-800 bg-[#0E131D] text-slate-400 hover:text-slate-200'
              }`}
            >
              {mode === 'react' ? 'ReAct' : 'Plan-Exec-Verify'}
            </button>
          ))}
        </div>

        <div>
          <div className="mb-1 flex justify-between text-[11px] text-slate-400">
            <span>Max Steps</span>
            <span className="font-mono text-slate-200">{config.max_steps}</span>
          </div>
          <input
            type="range"
            min={2}
            max={30}
            value={config.max_steps}
            onChange={(e) => onPatch({ max_steps: Number(e.target.value) })}
            className="w-full accent-cyan-400"
          />
        </div>

        <div className="grid grid-cols-3 gap-1.5">
          <div>
            <label className="mb-1 block text-[10px] text-slate-400">Token Budget</label>
            <input
              type="number"
              min={500}
              step={1000}
              value={config.token_budget}
              onChange={(e) => onPatch({ token_budget: Number(e.target.value) || 32000 })}
              className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1 font-mono text-xs text-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-[10px] text-slate-400">Cost Cap ($)</label>
            <input
              type="number"
              min={0.01}
              step={0.1}
              value={config.cost_cap_usd}
              onChange={(e) => onPatch({ cost_cap_usd: Number(e.target.value) || 1.0 })}
              className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1 font-mono text-xs text-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-[10px] text-slate-400">Loop Thresh</label>
            <input
              type="number"
              min={2}
              max={10}
              value={config.repeat_loop_threshold}
              onChange={(e) => onPatch({ repeat_loop_threshold: Number(e.target.value) || 3 })}
              className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1 font-mono text-xs text-slate-100"
            />
          </div>
        </div>
      </section>

      {/* Context Compaction & KV-Cache */}
      <section className="space-y-2.5 rounded-lg border border-slate-800/80 bg-[#131926] p-2.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
          <Layers className="h-3.5 w-3.5 text-cyan-400" /> Context & KV-Cache
        </div>

        <div>
          <label className="mb-1 block text-[10px] text-slate-400">Compaction Policy</label>
          <select
            value={config.compaction_policy}
            onChange={(e) => onPatch({ compaction_policy: e.target.value as CompactionPolicy })}
            className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1.5 text-xs text-slate-100"
          >
            <option value="prefix_stable">prefix_stable (KV-Preserving)</option>
            <option value="structured_working_memory">structured_working_memory</option>
            <option value="sliding_window">sliding_window</option>
            <option value="raw_full">raw_full (Uncompacted)</option>
          </select>
        </div>

        <div className="grid grid-cols-3 gap-1.5">
          <div>
            <label className="mb-1 block text-[10px] text-slate-400">Keep Turns</label>
            <input
              type="number"
              min={1}
              max={12}
              value={config.keep_recent_turns}
              onChange={(e) => onPatch({ keep_recent_turns: Number(e.target.value) || 4 })}
              className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1 font-mono text-xs text-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-[10px] text-slate-400">Trigger Ratio</label>
            <input
              type="number"
              min={0.1}
              max={0.95}
              step={0.05}
              value={config.compaction_trigger_ratio}
              onChange={(e) => onPatch({ compaction_trigger_ratio: Number(e.target.value) || 0.65 })}
              className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1 font-mono text-xs text-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-[10px] text-slate-400">Window Tok</label>
            <input
              type="number"
              min={512}
              step={512}
              value={config.context_window_tokens}
              onChange={(e) => onPatch({ context_window_tokens: Number(e.target.value) || 8192 })}
              className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1 font-mono text-xs text-slate-100"
            />
          </div>
        </div>

        <label className="flex cursor-pointer items-center justify-between rounded border border-slate-800 bg-[#0B101B] px-2.5 py-1.5">
          <span className="text-[11px] text-slate-300">Prefix Pinning (KV Stable)</span>
          <input
            type="checkbox"
            checked={config.prefix_pinning}
            onChange={(e) => onPatch({ prefix_pinning: e.target.checked })}
            className="h-3.5 w-3.5 accent-cyan-400"
          />
        </label>
      </section>

      {/* MCP Tool Routing */}
      <section className="space-y-2 rounded-lg border border-slate-800/80 bg-[#131926] p-2.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
          <Zap className="h-3.5 w-3.5 text-emerald-400" /> MCP 64-Tool Router
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          {(['dynamic_topk', 'full_dump'] as ToolRoutingMode[]).map((rm) => (
            <button
              key={rm}
              type="button"
              onClick={() => onPatch({ tool_routing_mode: rm })}
              className={`rounded border px-2 py-1.5 text-[11px] font-medium transition ${
                config.tool_routing_mode === rm
                  ? 'border-emerald-400/70 bg-emerald-500/15 text-emerald-200'
                  : 'border-slate-800 bg-[#0E131D] text-slate-400 hover:text-slate-200'
              }`}
            >
              {rm === 'dynamic_topk' ? 'Dynamic Top-K' : 'Full Dump (64)'}
            </button>
          ))}
        </div>
        <div>
          <div className="mb-1 flex justify-between text-[11px] text-slate-400">
            <span>Top-K Tools</span>
            <span className="font-mono text-slate-200">{config.tool_top_k}</span>
          </div>
          <input
            type="range"
            min={1}
            max={20}
            value={config.tool_top_k}
            disabled={config.tool_routing_mode === 'full_dump'}
            onChange={(e) => onPatch({ tool_top_k: Number(e.target.value) })}
            className="w-full accent-emerald-400 disabled:opacity-40"
          />
        </div>
      </section>

      {/* Safety, Schema & HITL */}
      <section className="space-y-2 rounded-lg border border-slate-800/80 bg-[#131926] p-2.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
          <Shield className="h-3.5 w-3.5 text-rose-400" /> Guardrails & HITL
        </div>

        <div>
          <label className="mb-1 block text-[10px] text-slate-400">Injection Guard</label>
          <div className="grid grid-cols-3 gap-1">
            {(['block', 'warn', 'off'] as InjectionGuardMode[]).map((gm) => (
              <button
                key={gm}
                type="button"
                onClick={() => onPatch({ injection_guard_mode: gm })}
                className={`rounded border py-1 text-[11px] font-medium uppercase ${
                  config.injection_guard_mode === gm
                    ? gm === 'block'
                      ? 'border-rose-400/70 bg-rose-500/15 text-rose-200'
                      : gm === 'warn'
                        ? 'border-amber-400/70 bg-amber-500/15 text-amber-200'
                        : 'border-slate-500 bg-slate-700/40 text-slate-200'
                    : 'border-slate-800 bg-[#0B101B] text-slate-400'
                }`}
              >
                {gm}
              </button>
            ))}
          </div>
        </div>

        <div>
          <label className="mb-1 block text-[10px] text-slate-400">HITL Gate Mode</label>
          <select
            value={config.hitl_mode}
            onChange={(e) => onPatch({ hitl_mode: e.target.value as HitlMode })}
            className="w-full rounded border border-slate-700 bg-[#0B101B] px-2 py-1.5 text-xs text-slate-100"
          >
            <option value="dangerous_only">dangerous_only (Side-Effects)</option>
            <option value="every_step">every_step (Breakpoint All)</option>
            <option value="off">off (Autonomous)</option>
          </select>
        </div>

        <label className="flex cursor-pointer items-center justify-between rounded border border-slate-800 bg-[#0B101B] px-2.5 py-1.5">
          <span className="text-[11px] text-slate-300">Strict Schema Self-Heal</span>
          <input
            type="checkbox"
            checked={config.strict_schema_heal}
            onChange={(e) => onPatch({ strict_schema_heal: e.target.checked })}
            className="h-3.5 w-3.5 accent-cyan-400"
          />
        </label>
      </section>

      {/* Chaos Fault Injection */}
      <section className="space-y-2 rounded-lg border border-slate-800/80 bg-[#131926] p-2.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
            <AlertTriangle className="h-3.5 w-3.5 text-amber-400" /> Chaos Middleware
          </div>
          <input
            type="checkbox"
            aria-label="Enable Chaos Middleware"
            checked={config.chaos.enabled}
            onChange={(e) => updateChaos({ enabled: e.target.checked })}
            className="h-3.5 w-3.5 accent-amber-400"
          />
        </div>

        <div className="grid grid-cols-2 gap-2 text-[10px] text-slate-400">
          <div>
            <div className="flex justify-between">
              <span>Timeout %</span>
              <span className="font-mono text-slate-200">{Math.round(config.chaos.timeout_prob * 100)}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={0.8}
              step={0.05}
              value={config.chaos.timeout_prob}
              onChange={(e) => updateChaos({ timeout_prob: Number(e.target.value) })}
              className="w-full accent-amber-400"
            />
          </div>
          <div>
            <div className="flex justify-between">
              <span>503 Err %</span>
              <span className="font-mono text-slate-200">{Math.round(config.chaos.transient_error_prob * 100)}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={0.8}
              step={0.05}
              value={config.chaos.transient_error_prob}
              onChange={(e) => updateChaos({ transient_error_prob: Number(e.target.value) })}
              className="w-full accent-amber-400"
            />
          </div>
          <div>
            <div className="flex justify-between">
              <span>Inject %</span>
              <span className="font-mono text-slate-200">{Math.round(config.chaos.injection_payload_prob * 100)}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={1}
              step={0.1}
              value={config.chaos.injection_payload_prob}
              onChange={(e) => updateChaos({ injection_payload_prob: Number(e.target.value) })}
              className="w-full accent-rose-400"
            />
          </div>
          <div>
            <div className="flex justify-between">
              <span>Bad JSON %</span>
              <span className="font-mono text-slate-200">{Math.round(config.chaos.malformed_json_prob * 100)}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={0.8}
              step={0.05}
              value={config.chaos.malformed_json_prob}
              onChange={(e) => updateChaos({ malformed_json_prob: Number(e.target.value) })}
              className="w-full accent-amber-400"
            />
          </div>
          <div>
            <div className="flex justify-between">
              <span>Retries</span>
              <span className="font-mono text-slate-200">{config.chaos.max_retries}</span>
            </div>
            <input
              type="range"
              min={0}
              max={5}
              step={1}
              value={config.chaos.max_retries}
              onChange={(e) => updateChaos({ max_retries: Number(e.target.value) })}
              className="w-full accent-amber-400"
            />
          </div>
        </div>

        <label className="flex cursor-pointer items-center justify-between rounded border border-slate-800 bg-[#0B101B] px-2.5 py-1.5">
          <span className="text-[11px] text-slate-300">Route LLM via NIO :8088</span>
          <input
            type="checkbox"
            checked={config.use_gateway}
            onChange={(e) => onPatch({ use_gateway: e.target.checked })}
            className="h-3.5 w-3.5 accent-cyan-400"
          />
        </label>
      </section>
    </aside>
  );
}
