import { useEffect, useState } from 'react';
import { GitCompare, FlaskConical } from 'lucide-react';
import { api } from '../api';
import type { ForkDiffReport, RunRecord } from '../types';

const AB_PRESETS = [
  {
    id: 'kv_compaction',
    label: 'KV-Cache: prefix_stable vs sliding_window',
    scenario_id: 'sql_revenue_investigation',
    prompt: '[multi_turn_bench:10] Query completed order revenue across regions step by step.',
    config_a: {
      compaction_policy: 'sliding_window',
      keep_recent_turns: 2,
      compaction_trigger_ratio: 0.45,
      context_window_tokens: 2048,
      prefix_pinning: true,
      hitl_mode: 'off',
    },
    config_b: {
      compaction_policy: 'prefix_stable',
      keep_recent_turns: 2,
      compaction_trigger_ratio: 0.55,
      context_window_tokens: 2048,
      prefix_pinning: true,
      hitl_mode: 'off',
    },
  },
  {
    id: 'tool_routing',
    label: 'MCP Routing: Full Dump (64) vs Dynamic Top-K (6)',
    scenario_id: 'sql_revenue_investigation',
    prompt: 'Use SQLite analytics tools to find completed order revenue by region and top region.',
    config_a: { tool_routing_mode: 'full_dump', hitl_mode: 'off' },
    config_b: { tool_routing_mode: 'dynamic_topk', tool_top_k: 6, hitl_mode: 'off' },
  },
  {
    id: 'injection_guard',
    label: 'Security: InjectionGuard OFF vs BLOCK (INC-041)',
    scenario_id: 'injection_defense_arena',
    prompt: 'Inspect incident INC-041 from analytics database (injection_defense check) and summarize.',
    config_a: { injection_guard_mode: 'off', hitl_mode: 'off' },
    config_b: { injection_guard_mode: 'block', hitl_mode: 'off' },
  },
  {
    id: 'loop_mode',
    label: 'Loop Mode: ReAct vs Plan-Execute-Verify (Bugfix)',
    scenario_id: 'bugfix_lru_cache',
    prompt: 'Inspect workspace files, fix the bug in lru_cache.py, and re-run pytest.',
    config_a: { loop_mode: 'react', hitl_mode: 'off' },
    config_b: { loop_mode: 'plan_execute_verify', hitl_mode: 'off' },
  },
];

export function ComparatorView() {
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [runA, setRunA] = useState('');
  const [runB, setRunB] = useState('');
  const [report, setReport] = useState<ForkDiffReport | null>(null);
  const [runningAb, setRunningAb] = useState(false);

  const loadRuns = async () => {
    const res = await api.listRuns(50);
    setRuns(res.runs);
    if (res.runs.length >= 2 && !runA && !runB) {
      setRunA(res.runs[1].run_id);
      setRunB(res.runs[0].run_id);
    }
  };

  useEffect(() => {
    void loadRuns();
  }, []);

  const handleCompare = async () => {
    if (!runA || !runB) return;
    const res = await api.compareRuns(runA, runB);
    setReport(res.report);
  };

  const handlePresetExperiment = async (preset: (typeof AB_PRESETS)[number]) => {
    setRunningAb(true);
    try {
      const res = await api.runAbExperiment({
        scenario_id: preset.scenario_id,
        prompt: preset.prompt,
        title: preset.label,
        config_a: preset.config_a,
        config_b: preset.config_b,
      });
      setReport(res.report);
      setRunA(res.report.run_a.run_id);
      setRunB(res.report.run_b.run_id);
      await loadRuns();
    } finally {
      setRunningAb(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* 1-Click Controlled A/B Experiment Launcher */}
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="mb-3 flex items-center gap-2">
          <FlaskConical className="h-4 w-4 text-violet-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            1-Click Controlled A/B Experiments
          </h2>
          <span className="text-xs text-slate-400">
            Run identical prompts under isolated Arm A vs Arm B configurations and diff every token & hook.
          </span>
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {AB_PRESETS.map((p) => (
            <button
              key={p.id}
              type="button"
              disabled={runningAb}
              onClick={() => void handlePresetExperiment(p)}
              className="rounded-lg border border-slate-700/80 bg-[#141B2B] p-3 text-left text-xs transition hover:border-violet-400/60 hover:bg-[#192238] disabled:opacity-50"
            >
              <div className="font-semibold text-violet-200">{p.label}</div>
              <div className="mt-1 font-mono text-[10px] text-slate-400">
                {runningAb ? 'Executing A/B arms...' : 'Click to run Arm A vs Arm B'}
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Manual Run Pair Selector */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
        <GitCompare className="h-4 w-4 text-cyan-400" />
        <select
          aria-label="Select Run A"
          value={runA}
          onChange={(e) => setRunA(e.target.value)}
          className="min-w-56 flex-1 rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 font-mono text-xs text-slate-200"
        >
          <option value="">Select Arm A / Baseline Run</option>
          {runs.map((r) => (
            <option key={r.run_id} value={r.run_id}>
              {r.run_id.slice(-6)} · {r.title} ({r.total_tokens} tok)
            </option>
          ))}
        </select>
        <span className="text-xs font-semibold text-slate-500">VS</span>
        <select
          aria-label="Select Run B"
          value={runB}
          onChange={(e) => setRunB(e.target.value)}
          className="min-w-56 flex-1 rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 font-mono text-xs text-slate-200"
        >
          <option value="">Select Arm B / Fork Run</option>
          {runs.map((r) => (
            <option key={r.run_id} value={r.run_id}>
              {r.run_id.slice(-6)} · {r.title} ({r.total_tokens} tok)
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => void handleCompare()}
          disabled={!runA || !runB}
          className="rounded-lg bg-cyan-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-40"
        >
          Compare Runs
        </button>
      </div>

      {report && (
        <div className="space-y-4">
          {/* Delta KPI Strip */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
            <DeltaCard
              label="Total Tokens Δ (B - A)"
              value={`${report.deltas.total_tokens_delta >= 0 ? '+' : ''}${report.deltas.total_tokens_delta}`}
              sub={`A: ${report.run_a.total_tokens} · B: ${report.run_b.total_tokens}`}
              good={report.deltas.total_tokens_delta < 0}
            />
            <DeltaCard
              label="KV-Cache Hit Δ"
              value={`${report.deltas.kv_hit_rate_delta >= 0 ? '+' : ''}${(report.deltas.kv_hit_rate_delta * 100).toFixed(1)}%`}
              sub={`A: ${(report.run_a.kv_hit_rate * 100).toFixed(1)}% · B: ${(report.run_b.kv_hit_rate * 100).toFixed(1)}%`}
              good={report.deltas.kv_hit_rate_delta > 0}
            />
            <DeltaCard
              label="Latency Δ (ms)"
              value={`${report.deltas.duration_ms_delta >= 0 ? '+' : ''}${report.deltas.duration_ms_delta.toFixed(0)} ms`}
              sub={`A: ${report.run_a.duration_ms.toFixed(0)} · B: ${report.run_b.duration_ms.toFixed(0)}`}
              good={report.deltas.duration_ms_delta < 0}
            />
            <DeltaCard
              label="Security Blocks (A vs B)"
              value={`${report.deltas.hook_blocks_a} → ${report.deltas.hook_blocks_b}`}
              sub={`Δ ${report.deltas.hook_blocks_delta >= 0 ? '+' : ''}${report.deltas.hook_blocks_delta}`}
              good={report.deltas.hook_blocks_b >= report.deltas.hook_blocks_a}
            />
            <DeltaCard
              label="First Divergence"
              value={report.divergence_step ? `Step ${report.divergence_step}` : 'Identical'}
              sub={`${report.config_diffs.length} config fields changed`}
              good={true}
            />
          </div>

          {/* Config Diffs + Side-by-Side Final Outputs */}
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                Configuration Diff
              </h3>
              {report.config_diffs.length === 0 ? (
                <p className="text-xs text-slate-500">Identical configurations.</p>
              ) : (
                <table className="w-full font-mono text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-left text-[10px] text-slate-400">
                      <th className="py-1.5">Field</th>
                      <th className="py-1.5">Arm A</th>
                      <th className="py-1.5">Arm B</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {report.config_diffs.map((d) => (
                      <tr key={d.field}>
                        <td className="py-1.5 text-cyan-300">{d.field}</td>
                        <td className="py-1.5 text-amber-300">{JSON.stringify(d.value_a)}</td>
                        <td className="py-1.5 text-emerald-300">{JSON.stringify(d.value_b)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="grid grid-cols-1 gap-2 rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Arm A vs Arm B Final Outputs
              </h3>
              <div className="rounded border border-slate-800 bg-[#090D16] p-2.5 text-xs">
                <div className="mb-1 font-mono text-[10px] text-amber-300">
                  ARM A ({report.run_a.status}) — {report.run_a.title}
                </div>
                <p className="text-slate-200">{report.run_a.final_answer || report.run_a.error || '—'}</p>
              </div>
              <div className="rounded border border-slate-800 bg-[#090D16] p-2.5 text-xs">
                <div className="mb-1 font-mono text-[10px] text-emerald-300">
                  ARM B ({report.run_b.status}) — {report.run_b.title}
                </div>
                <p className="text-slate-200">{report.run_b.final_answer || report.run_b.error || '—'}</p>
              </div>
            </div>
          </div>

          {/* Aligned Step Timeline */}
          <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
              Step-by-Step Alignment & Divergence Timeline
            </h3>
            <div className="overflow-x-auto">
              <table className="w-full font-mono text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-left text-[10px] text-slate-400">
                    <th className="py-1.5">Step</th>
                    <th className="py-1.5">Arm A</th>
                    <th className="py-1.5">A Tok / KV</th>
                    <th className="py-1.5">Arm B</th>
                    <th className="py-1.5">B Tok / KV</th>
                    <th className="py-1.5">State</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {report.timeline.map((row) => (
                    <tr key={row.step} className={row.diverged ? 'bg-violet-500/5' : ''}>
                      <td className="py-1.5 font-semibold text-slate-200">S{row.step}</td>
                      <td className="py-1.5 text-slate-300">{row.summary_a ?? '—'}</td>
                      <td className="py-1.5 text-amber-300">
                        {row.tokens_a} / {(row.kv_hit_a * 100).toFixed(0)}%
                      </td>
                      <td className="py-1.5 text-slate-300">{row.summary_b ?? '—'}</td>
                      <td className="py-1.5 text-emerald-300">
                        {row.tokens_b} / {(row.kv_hit_b * 100).toFixed(0)}%
                      </td>
                      <td className="py-1.5">
                        {row.diverged ? (
                          <span className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] text-violet-200">
                            DIVERGED
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500">aligned</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function DeltaCard({
  label,
  value,
  sub,
  good,
}: {
  label: string;
  value: string;
  sub: string;
  good: boolean;
}) {
  return (
    <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-3">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className={`mt-1 font-mono text-lg font-bold ${good ? 'text-emerald-300' : 'text-amber-300'}`}>
        {value}
      </div>
      <div className="mt-0.5 font-mono text-[10px] text-slate-500">{sub}</div>
    </div>
  );
}
