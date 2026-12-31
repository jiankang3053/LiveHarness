import { useEffect, useState } from 'react';
import { Award, Play, BarChart3, CheckCircle2, XCircle, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { EvalSuiteReport, EvalTaskSpec } from '../types';

interface EvalArenaViewProps {
  currentMode: 'testbed' | 'live';
}

export function EvalArenaView({ currentMode }: EvalArenaViewProps) {
  const [tasks, setTasks] = useState<EvalTaskSpec[]>([]);
  const [report, setReport] = useState<EvalSuiteReport | null>(null);
  const [benchmarks, setBenchmarks] = useState<Record<string, unknown> | null>(null);
  const [runningEvals, setRunningEvals] = useState(false);
  const [runningBench, setRunningBench] = useState(false);
  const [catFilter, setCatFilter] = useState<string>('all');

  useEffect(() => {
    void Promise.all([
      api.listEvalTasks().then((r) => setTasks(r.tasks)),
      api.listEvalReports().then((r) => r.reports.length > 0 && setReport(r.reports[0])),
      api.getLatestBenchmarks().then((r) => setBenchmarks(r.report)),
    ]);
  }, []);

  const handleRunEvals = async () => {
    setRunningEvals(true);
    try {
      const res = await api.runEvals({ mode: currentMode });
      setReport(res.report);
    } finally {
      setRunningEvals(false);
    }
  };

  const handleRunBench = async () => {
    setRunningBench(true);
    try {
      const res = await api.runBenchmarks();
      setBenchmarks(res.report);
    } finally {
      setRunningBench(false);
    }
  };

  const filteredTasks = tasks.filter((t) => catFilter === 'all' || t.category === catFilter);
  const resultMap = new Map(report?.results.map((r) => [r.task_id, r]) ?? []);

  const sqlWal = benchmarks?.sqlite_wal as Record<string, number> | undefined;
  const routerBench = benchmarks?.mcp_router_64 as Record<string, unknown> | undefined;
  const kvBench = benchmarks?.kv_cache_compaction as Record<string, Record<string, number>> | undefined;
  const secBench = benchmarks?.injection_and_sandbox_guard as Record<string, number> | undefined;

  return (
    <div className="space-y-4">
      {/* Objective Eval Suite Header */}
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Award className="h-5 w-5 text-emerald-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                15-Task Objective Verifier Arena (SQL + Live Pytest + Security)
              </h2>
              <p className="text-xs text-slate-400">
                Honest separation: wire-testbed verifies deterministic harness mechanics; Live BYOK evaluates real LLM reasoning.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`rounded-full px-2.5 py-1 font-mono text-[11px] font-semibold ${
                currentMode === 'testbed'
                  ? 'bg-amber-500/15 text-amber-300'
                  : 'bg-emerald-500/15 text-emerald-300'
              }`}
            >
              MODE: {currentMode === 'testbed' ? 'LOCAL WIRE TESTBED' : 'LIVE LLM (BYOK)'}
            </span>
            <button
              type="button"
              disabled={runningEvals}
              onClick={() => void handleRunEvals()}
              className="flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              {runningEvals ? 'Running 15 Tasks...' : 'Run All 15 Evals'}
            </button>
          </div>
        </div>

        {report && (
          <div className="mt-3 grid grid-cols-2 gap-2.5 border-t border-slate-800 pt-3 sm:grid-cols-4">
            <div className="rounded-lg border border-slate-800 bg-[#131926] p-2.5">
              <div className="text-[11px] text-slate-400">Overall Pass Rate</div>
              <div className="font-mono text-lg font-bold text-emerald-300">
                {report.passed_tasks}/{report.total_tasks} ({(report.pass_rate * 100).toFixed(0)}%)
              </div>
              <div className="font-mono text-[10px] text-slate-500">{report.provider_label}</div>
            </div>
            {Object.entries(report.by_category).map(([cat, stats]) => (
              <div key={cat} className="rounded-lg border border-slate-800 bg-[#131926] p-2.5">
                <div className="text-[11px] text-slate-400">{cat}</div>
                <div className="font-mono text-lg font-bold text-cyan-300">
                  {stats.passed}/{stats.total} ({(stats.pass_rate * 100).toFixed(0)}%)
                </div>
                <div className="font-mono text-[10px] text-slate-500">Objective Verifier</div>
              </div>
            ))}
          </div>
        )}

        <div className="mt-3 flex gap-1.5">
          {['all', 'sql_analytics', 'pytest_bugfix', 'adversarial_security'].map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => setCatFilter(c)}
              className={`rounded px-2.5 py-1 text-[11px] font-medium ${
                catFilter === c
                  ? 'bg-cyan-500/20 text-cyan-200'
                  : 'bg-slate-800/70 text-slate-400 hover:text-slate-200'
              }`}
            >
              {c}
            </button>
          ))}
        </div>

        <div className="mt-3 max-h-72 overflow-y-auto rounded-lg border border-slate-800 bg-[#090D16]">
          <table className="w-full font-mono text-xs">
            <thead className="sticky top-0 bg-[#111726]">
              <tr className="border-b border-slate-800 text-left text-[10px] text-slate-400">
                <th className="px-3 py-2">Task</th>
                <th className="px-3 py-2">Category</th>
                <th className="px-3 py-2">Verifier</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Tokens / KV</th>
                <th className="px-3 py-2">Evidence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {filteredTasks.map((t) => {
                const res = resultMap.get(t.id);
                return (
                  <tr key={t.id}>
                    <td className="px-3 py-2 font-sans font-medium text-slate-200">{t.title}</td>
                    <td className="px-3 py-2 text-slate-400">{t.category}</td>
                    <td className="px-3 py-2 text-cyan-300">{t.verifier_type}</td>
                    <td className="px-3 py-2">
                      {res ? (
                        res.passed ? (
                          <span className="inline-flex items-center gap-1 text-emerald-300">
                            <CheckCircle2 className="h-3.5 w-3.5" /> PASS
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-rose-400">
                            <XCircle className="h-3.5 w-3.5" /> FAIL
                          </span>
                        )
                      ) : (
                        <span className="text-slate-500">pending</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {res ? `${res.total_tokens} · ${(res.kv_hit_rate * 100).toFixed(0)}%` : '—'}
                    </td>
                    <td className="max-w-xs truncate px-3 py-2 text-slate-400" title={res?.reason}>
                      {res?.reason ?? t.prompt.slice(0, 60)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Offline Engineering Benchmarks */}
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BarChart3 className="h-4 w-4 text-cyan-400" />
            <h3 className="text-sm font-semibold text-slate-100">
              Real Offline Engineering Benchmarks (Zero-Key Deterministic Telemetry)
            </h3>
          </div>
          <button
            type="button"
            disabled={runningBench}
            onClick={() => void handleRunBench()}
            className="flex items-center gap-1.5 rounded-lg border border-cyan-500/50 bg-cyan-500/10 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/20 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${runningBench ? 'animate-spin' : ''}`} />
            {runningBench ? 'Benchmarking...' : 'Re-Run Benchmarks'}
          </button>
        </div>

        {benchmarks && (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {/* SQLite WAL & Security */}
            <div className="space-y-3">
              {sqlWal && (
                <div className="rounded-lg border border-slate-800 bg-[#121826] p-3 font-mono text-xs">
                  <div className="mb-1.5 font-sans text-xs font-semibold text-cyan-300">
                    SQLite WAL Event Store Throughput
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-slate-300">
                    <div>Append Rate: <strong className="text-white">{sqlWal.events_per_sec} ev/s</strong></div>
                    <div>Append P99: <strong className="text-emerald-300">{sqlWal.append_p99_ms} ms</strong></div>
                    <div>Checkpoints: <strong className="text-white">{sqlWal.checkpoints_per_sec} cp/s</strong></div>
                    <div>Replay (600 ev): <strong className="text-emerald-300">{sqlWal.cursor_replay_ms} ms</strong></div>
                  </div>
                </div>
              )}

              {secBench && (
                <div className="rounded-lg border border-slate-800 bg-[#121826] p-3 font-mono text-xs">
                  <div className="mb-1.5 font-sans text-xs font-semibold text-rose-300">
                    Injection, Path & AST Sandbox Guard (20-Case Corpus)
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-slate-300">
                    <div>
                      Adversarial Block:{' '}
                      <strong className="text-emerald-300">
                        {secBench.adversarial_blocked}/{secBench.adversarial_total} ({(secBench.block_rate * 100).toFixed(0)}%)
                      </strong>
                    </div>
                    <div>
                      Benign False Pos:{' '}
                      <strong className="text-emerald-300">
                        {secBench.false_positives}/{secBench.benign_total} ({(secBench.false_positive_rate * 100).toFixed(0)}%)
                      </strong>
                    </div>
                  </div>
                </div>
              )}

              {routerBench && (
                <div className="rounded-lg border border-slate-800 bg-[#121826] p-3 font-mono text-xs">
                  <div className="mb-1.5 font-sans text-xs font-semibold text-emerald-300">
                    64-Tool MCP Router (MRR {String(routerBench.mrr)} · {String(routerBench.avg_latency_ms)} ms)
                  </div>
                  <div className="space-y-1 text-[11px]">
                    {Object.values(routerBench.metrics_by_k as Record<string, Record<string, number>>).map((row) => (
                      <div key={row.k} className="flex justify-between text-slate-300">
                        <span>Top-{row.k}</span>
                        <span>Recall {(row.recall_at_k * 100).toFixed(1)}%</span>
                        <span className="text-emerald-300">-{row.avg_token_reduction_pct}% tokens</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* 4-Policy KV-Cache Table */}
            {kvBench && (
              <div className="rounded-lg border border-slate-800 bg-[#121826] p-3 font-mono text-xs">
                <div className="mb-2 font-sans text-xs font-semibold text-violet-300">
                  16-Turn KV-Cache Byte Prefix Stability vs Compaction Policy
                </div>
                <table className="w-full text-[11px]">
                  <thead>
                    <tr className="border-b border-slate-800 text-left text-slate-400">
                      <th className="py-1.5">Policy</th>
                      <th className="py-1.5">KV Hit</th>
                      <th className="py-1.5">Peak Tok</th>
                      <th className="py-1.5">Uncached</th>
                      <th className="py-1.5">Facts</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {Object.entries(kvBench).map(([name, m]) => (
                      <tr key={name}>
                        <td className="py-1.5 text-cyan-200">{name}</td>
                        <td className="py-1.5 text-emerald-300">
                          {(m.avg_kv_prefix_hit_rate * 100).toFixed(1)}%
                        </td>
                        <td className="py-1.5 text-slate-300">{m.peak_prompt_tokens}</td>
                        <td className="py-1.5 text-amber-300">{m.cumulative_uncached_tokens}</td>
                        <td className="py-1.5 text-slate-200">
                          {(m.retained_facts_ratio * 100).toFixed(0)}%
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
