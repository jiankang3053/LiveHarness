import { useEffect, useState } from 'react';
import { Server, Search, Terminal, Play } from 'lucide-react';
import { api } from '../api';
import type { McpServerStatus, RoutePlanResult, ToolDefinition, ToolRoutingMode } from '../types';

const SAMPLE_QUERIES = [
  'Query Q4 APAC completed revenue and check SEV1 incident costs in SQLite',
  'Read lru_cache.py, apply a bugfix patch, and re-run pytest',
  'Check Kubernetes pod restarts and Prometheus p99 latency spikes',
  'Scan repository for leaked API keys and check IAM permissions',
];

const TOOL_ARG_DEFAULTS: Record<string, Record<string, unknown>> = {
  sql_list_tables: {},
  sql_describe_table: { table: 'orders' },
  sql_query_readonly: { sql: 'SELECT region, COUNT(*) AS cnt FROM customers GROUP BY region', limit: 20 },
  sql_kpi_summary: {},
  fs_list_dir: { path: '.' },
  fs_read_file: { path: 'sample.txt', start_line: 1, end_line: 50 },
  fs_search_text: { pattern: 'def ', path: '.' },
  fs_write_file: { path: 'lab_note.txt', content: 'MCP lab verification' },
  fs_apply_patch: { path: 'lab_note.txt', target: 'verification', replacement: 'patched' },
  sandbox_run_python: { code: 'print(sum(range(1, 11)))', timeout_sec: 5 },
  sandbox_run_pytest: { target: '.' },
  ops_trigger_rollback: { service: 'auth-edge', target_version: 'v2.4.0', reason: 'lab_dry_run' },
};

export function McpLabView() {
  const [servers, setServers] = useState<McpServerStatus[]>([]);
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [query, setQuery] = useState(SAMPLE_QUERIES[0]);
  const [mode, setMode] = useState<ToolRoutingMode>('dynamic_topk');
  const [topK, setTopK] = useState(6);
  const [routePlan, setRoutePlan] = useState<RoutePlanResult | null>(null);

  const [selectedExecTool, setSelectedExecTool] = useState('sql_kpi_summary');
  const [execArgs, setExecArgs] = useState('{}');
  const [execResult, setExecResult] = useState<string>('');
  const [invoking, setInvoking] = useState(false);

  const loadStatus = async () => {
    const res = await api.getMcpStatus();
    setServers(res.servers);
    setTools(res.tools);
  };

  const runRoute = async (q = query, m = mode, k = topK) => {
    const res = await api.routeMcpTools({ query: q, mode: m, top_k: k });
    setRoutePlan(res.route_plan);
  };

  useEffect(() => {
    void loadStatus();
    void runRoute();
  }, []);

  const handleInvoke = async () => {
    setInvoking(true);
    try {
      const parsed = JSON.parse(execArgs) as Record<string, unknown>;
      const res = await api.invokeMcpTool({ tool_name: selectedExecTool, arguments: parsed });
      setExecResult(JSON.stringify(res, null, 2));
    } catch (err) {
      setExecResult(err instanceof Error ? err.message : String(err));
    } finally {
      setInvoking(false);
    }
  };

  const executableTools = tools.filter((t) => t.executable);

  return (
    <div className="space-y-4">
      {/* 3 Live Stdio MCP Servers */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {servers.map((srv) => (
          <div key={srv.name} className="rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Server className="h-4 w-4 text-cyan-400" />
                <span className="font-mono text-xs font-semibold text-slate-100">{srv.name}</span>
              </div>
              <span
                className={`rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold ${
                  srv.connected
                    ? 'bg-emerald-500/15 text-emerald-300'
                    : 'bg-rose-500/15 text-rose-300'
                }`}
              >
                {srv.connected ? `PID ${srv.pid}` : 'OFFLINE'}
              </span>
            </div>
            <div className="mt-2 font-mono text-[11px] text-slate-400">
              {srv.tool_count} tools · handshake {srv.last_latency_ms} ms · JSON-RPC 2.0 stdio
            </div>
            <div className="mt-2 flex flex-wrap gap-1">
              {srv.tools.map((t) => (
                <span
                  key={t}
                  className="rounded border border-slate-800 bg-[#151C2C] px-1.5 py-0.5 font-mono text-[10px] text-cyan-200"
                >
                  {t}
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>

      {/* 64-Tool Dynamic Router Playground */}
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Search className="h-4 w-4 text-emerald-400" />
            <h2 className="text-sm font-semibold text-slate-100">
              64-Tool Dynamic MCP Router Playground (BM25 + Semantic Tag Ranker)
            </h2>
          </div>
          {routePlan && (
            <div className="flex items-center gap-3 font-mono text-xs">
              <span className="text-slate-400">
                Full Dump: <strong className="text-amber-300">{routePlan.full_dump_tokens} tok</strong>
              </span>
              <span className="text-slate-400">
                Routed: <strong className="text-emerald-300">{routePlan.routed_tokens} tok</strong>
              </span>
              <span className="rounded bg-emerald-500/15 px-2 py-0.5 font-semibold text-emerald-300">
                -{routePlan.token_reduction_pct}% tokens · {routePlan.latency_ms} ms
              </span>
            </div>
          )}
        </div>

        <div className="mb-3 flex flex-wrap gap-1.5">
          {SAMPLE_QUERIES.map((sq) => (
            <button
              key={sq}
              type="button"
              onClick={() => {
                setQuery(sq);
                void runRoute(sq, mode, topK);
              }}
              className="rounded border border-slate-800 bg-[#151C2C] px-2.5 py-1 text-[11px] text-slate-300 hover:border-cyan-500/50"
            >
              {sq.slice(0, 56)}…
            </button>
          ))}
        </div>

        <div className="mb-3 flex flex-wrap items-center gap-2.5">
          <input
            type="text"
            aria-label="Router Query"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              void runRoute(e.target.value, mode, topK);
            }}
            className="min-w-64 flex-1 rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 text-xs text-slate-100"
          />
          <select
            value={mode}
            onChange={(e) => {
              const m = e.target.value as ToolRoutingMode;
              setMode(m);
              void runRoute(query, m, topK);
            }}
            className="rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 text-xs text-slate-100"
          >
            <option value="dynamic_topk">Dynamic Top-K</option>
            <option value="full_dump">Full Dump (64)</option>
          </select>
          <div className="flex items-center gap-2 rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-1.5 text-xs">
            <span className="text-slate-400">Top-K:</span>
            <input
              type="range"
              min={1}
              max={20}
              value={topK}
              disabled={mode === 'full_dump'}
              onChange={(e) => {
                const k = Number(e.target.value);
                setTopK(k);
                void runRoute(query, mode, k);
              }}
              className="w-24 accent-emerald-400"
            />
            <span className="font-mono text-emerald-300">{topK}</span>
          </div>
        </div>

        {routePlan && (
          <div className="max-h-64 overflow-y-auto rounded-lg border border-slate-800 bg-[#090D16]">
            <table className="w-full font-mono text-xs">
              <thead className="sticky top-0 bg-[#111726]">
                <tr className="border-b border-slate-800 text-left text-[10px] text-slate-400">
                  <th className="px-3 py-2">Rank</th>
                  <th className="px-3 py-2">Tool</th>
                  <th className="px-3 py-2">Domain</th>
                  <th className="px-3 py-2">Score</th>
                  <th className="px-3 py-2">Matched Terms</th>
                  <th className="px-3 py-2">Tokens</th>
                  <th className="px-3 py-2">Type</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {routePlan.matches.map((m, idx) => (
                  <tr key={m.name} className="hover:bg-slate-800/20">
                    <td className="px-3 py-1.5 text-slate-500">#{idx + 1}</td>
                    <td className="px-3 py-1.5 font-semibold text-cyan-200">{m.name}</td>
                    <td className="px-3 py-1.5 text-slate-400">{m.domain}</td>
                    <td className="px-3 py-1.5 text-emerald-300">{m.score.toFixed(3)}</td>
                    <td className="px-3 py-1.5 text-slate-400">{m.matched_terms.join(', ') || '—'}</td>
                    <td className="px-3 py-1.5 text-slate-300">{m.estimated_tokens}</td>
                    <td className="px-3 py-1.5">
                      {m.executable ? (
                        <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                          LIVE STDIO
                        </span>
                      ) : (
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                          CATALOG
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Live Stdio Tool Invoker */}
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="mb-3 flex items-center gap-2">
          <Terminal className="h-4 w-4 text-cyan-400" />
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
            Live Stdio JSON-RPC 2.0 Tool Tester
          </h3>
        </div>
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div className="space-y-2">
            <select
              value={selectedExecTool}
              onChange={(e) => {
                const name = e.target.value;
                setSelectedExecTool(name);
                setExecArgs(JSON.stringify(TOOL_ARG_DEFAULTS[name] ?? {}, null, 2));
              }}
              className="w-full rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 font-mono text-xs text-slate-100"
            >
              {executableTools.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.name} ({t.server})
                </option>
              ))}
            </select>
            <textarea
              rows={4}
              value={execArgs}
              onChange={(e) => setExecArgs(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-[#080B12] p-2.5 font-mono text-xs text-cyan-100"
            />
            <button
              type="button"
              disabled={invoking}
              onClick={() => void handleInvoke()}
              className="flex items-center gap-1.5 rounded-lg bg-cyan-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              {invoking ? 'Executing...' : 'Invoke via Stdio JSON-RPC'}
            </button>
          </div>
          <pre className="max-h-56 overflow-auto rounded-lg border border-slate-800 bg-[#080B12] p-3 font-mono text-[11px] text-emerald-200">
            {execResult || 'Tool output will appear here...'}
          </pre>
        </div>
      </div>
    </div>
  );
}
