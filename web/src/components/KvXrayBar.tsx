import { Activity, Hash, Layers } from 'lucide-react';
import type { KvXraySnapshot } from '../types';

interface KvXrayBarProps {
  snapshots: KvXraySnapshot[];
  selectedStep: number | null;
  onSelectStep: (step: number) => void;
}

export function KvXrayBar({ snapshots, selectedStep, onSelectStep }: KvXrayBarProps) {
  const latest = snapshots.length > 0 ? snapshots[snapshots.length - 1] : null;
  const active =
    (selectedStep ? snapshots.find((s) => s.step === selectedStep) : null) ?? latest;

  if (!active) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] px-4 py-3 text-xs text-slate-500">
        Context Window X-Ray & Byte-Level SHA-256 KV-Cache Prefix Meter — launch a run to inspect live prefix stability.
      </div>
    );
  }

  const b = active.breakdown;
  const windowTotal = Math.max(b.context_window_tokens, b.total_prompt_tokens, 1);
  const segs = [
    { key: 'system', label: 'System', val: b.system, color: 'bg-cyan-500' },
    { key: 'tools', label: 'Tools', val: b.tools, color: 'bg-indigo-500' },
    { key: 'working_memory', label: 'Working Mem', val: b.working_memory, color: 'bg-violet-500' },
    { key: 'history', label: 'History', val: b.history, color: 'bg-emerald-500' },
    { key: 'tool_outputs', label: 'Tool Outputs', val: b.tool_outputs, color: 'bg-amber-500' },
  ];
  const hitPct = (active.prefix_hit_rate * 100).toFixed(1);

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Layers className="h-4 w-4 text-cyan-400" />
          <span className="text-xs font-semibold text-slate-100">
            Context Window X-Ray (Step {active.step})
          </span>
          <span className="rounded border border-slate-700 bg-[#151C2C] px-2 py-0.5 font-mono text-[11px] text-slate-300">
            {active.compaction_policy} · pinning={active.prefix_pinning ? 'ON' : 'OFF'}
          </span>
          {active.compaction_triggered && (
            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] text-amber-300">
              Compacted ({active.compacted_messages_removed} msgs archived)
            </span>
          )}
        </div>

        <div className="flex items-center gap-3 font-mono text-xs">
          <div className="flex items-center gap-1 text-slate-300">
            <Hash className="h-3.5 w-3.5 text-cyan-400" />
            <span>SHA256:{active.prefix_sha256}</span>
          </div>
          <div
            className={`flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-semibold ${
              active.prefix_hit_rate >= 0.75
                ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                : active.prefix_hit_rate >= 0.45
                  ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
                  : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
            }`}
          >
            <Activity className="h-3 w-3" />
            <span>KV Hit: {hitPct}%</span>
            <span className="text-[10px] font-normal text-slate-400">
              ({active.lcp_bytes}/{active.payload_bytes} B)
            </span>
          </div>
          <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
            {active.first_diff_reason}
          </span>
        </div>
      </div>

      {/* Stacked Proportional Window Bar */}
      <div className="flex h-4 w-full overflow-hidden rounded-full border border-slate-800 bg-[#080B12]">
        {segs.map((s) => {
          const pct = (s.val / windowTotal) * 100;
          if (pct <= 0.2) return null;
          return (
            <div
              key={s.key}
              style={{ width: `${pct}%` }}
              title={`${s.label}: ${s.val} tokens (${pct.toFixed(1)}%)`}
              className={`${s.color} transition-all duration-300`}
            />
          );
        })}
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-3">
          {segs.map((s) => (
            <div key={s.key} className="flex items-center gap-1.5 text-slate-300">
              <span className={`inline-block h-2.5 w-2.5 rounded-sm ${s.color}`} />
              <span>{s.label}:</span>
              <span className="font-mono text-slate-100">{s.val}</span>
            </div>
          ))}
          <span className="font-mono text-slate-400">
            Total {b.total_prompt_tokens} / {b.context_window_tokens} tok ({b.utilization_pct}%)
          </span>
        </div>

        {/* Step selector pills */}
        <div className="flex items-center gap-1">
          {snapshots.map((sn) => (
            <button
              key={sn.step}
              type="button"
              onClick={() => onSelectStep(sn.step)}
              className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                sn.step === active.step
                  ? 'bg-cyan-500 text-slate-950 font-semibold'
                  : 'bg-slate-800 text-slate-400 hover:text-slate-200'
              }`}
            >
              S{sn.step}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
