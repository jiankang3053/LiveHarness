import { useMemo, useState } from 'react';
import { Terminal, CheckCircle2, Filter } from 'lucide-react';
import type { EventRecord, RunRecord } from '../types';

interface SseTerminalProps {
  run: RunRecord | null;
  events: EventRecord[];
  lastCursorSeq: number;
  sseConnected: boolean;
}

type CategoryFilter = 'all' | 'tools' | 'kv' | 'security' | 'chaos' | 'llm';

const EVENT_COLORS: Record<string, string> = {
  run_started: 'text-cyan-300',
  run_completed: 'text-emerald-300',
  run_failed: 'text-rose-400',
  circuit_breaker_tripped: 'text-rose-400',
  injection_blocked: 'text-rose-400',
  injection_detected: 'text-amber-300',
  hook_decision: 'text-amber-200',
  chaos_fault_injected: 'text-amber-400',
  chaos_retry: 'text-cyan-300',
  hitl_waiting: 'text-amber-300',
  hitl_resolved: 'text-emerald-300',
  tool_completed: 'text-emerald-300',
  tool_virtualized: 'text-violet-300',
  kv_xray: 'text-sky-300',
  plan_created: 'text-violet-300',
  verify_completed: 'text-emerald-300',
  checkpoint_saved: 'text-slate-400',
  llm_response: 'text-indigo-300',
};

export function SseTerminal({ run, events, lastCursorSeq, sseConnected }: SseTerminalProps) {
  const [filter, setFilter] = useState<CategoryFilter>('all');
  const [expandedSeq, setExpandedSeq] = useState<number | null>(null);

  const filtered = useMemo(() => {
    const base = events.filter((e) => e.event_type !== 'llm_token');
    if (filter === 'all') return base;
    if (filter === 'tools')
      return base.filter((e) =>
        ['tools_routed', 'tool_started', 'tool_completed', 'tool_virtualized'].includes(e.event_type),
      );
    if (filter === 'kv') return base.filter((e) => e.event_type === 'kv_xray');
    if (filter === 'security')
      return base.filter((e) =>
        ['hook_decision', 'injection_detected', 'injection_blocked', 'hitl_waiting', 'hitl_resolved'].includes(
          e.event_type,
        ),
      );
    if (filter === 'chaos')
      return base.filter((e) =>
        ['chaos_fault_injected', 'chaos_retry', 'circuit_breaker_tripped'].includes(e.event_type),
      );
    return base.filter((e) => ['llm_response', 'plan_created', 'verify_completed'].includes(e.event_type));
  }, [events, filter]);

  return (
    <div className="flex flex-col gap-3">
      {run?.final_answer && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-950/15 p-3.5">
          <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-emerald-300">
            <CheckCircle2 className="h-4 w-4" />
            Final Verified Output
          </div>
          <p className="whitespace-pre-wrap text-xs leading-relaxed text-slate-100">
            {run.final_answer}
          </p>
        </div>
      )}

      {run?.error && (
        <div className="rounded-xl border border-rose-500/50 bg-rose-950/20 p-3 text-xs font-mono text-rose-200">
          {run.error}
        </div>
      )}

      <div className="rounded-xl border border-slate-800 bg-[#0F141F]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <Terminal className="h-4 w-4 text-cyan-400" />
            <span className="text-xs font-semibold text-slate-200">
              Event-Sourced SSE Stream
            </span>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
              Last-Event-ID: {lastCursorSeq}
            </span>
            <span
              className={`h-2 w-2 rounded-full ${sseConnected ? 'bg-emerald-400 animate-pulse' : 'bg-slate-600'}`}
              title={sseConnected ? 'SSE Connected' : 'SSE Idle/Terminal'}
            />
          </div>

          <div className="flex items-center gap-1">
            <Filter className="mr-1 h-3 w-3 text-slate-500" />
            {(['all', 'tools', 'kv', 'security', 'chaos', 'llm'] as CategoryFilter[]).map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setFilter(f)}
                className={`rounded px-2 py-0.5 text-[10px] font-medium uppercase ${
                  filter === f
                    ? 'bg-cyan-500/20 text-cyan-200'
                    : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                }`}
              >
                {f}
              </button>
            ))}
          </div>
        </div>

        <div className="max-h-72 overflow-y-auto divide-y divide-slate-800/60 font-mono text-[11px]">
          {filtered.length === 0 ? (
            <div className="px-4 py-8 text-center text-slate-500">No events matching filter.</div>
          ) : (
            filtered.map((ev) => {
              const color = EVENT_COLORS[ev.event_type] ?? 'text-slate-300';
              const isOpen = expandedSeq === ev.seq;
              const summary = summarizePayload(ev);
              return (
                <div key={ev.seq} className="px-3 py-1.5 hover:bg-slate-800/30">
                  <button
                    type="button"
                    onClick={() => setExpandedSeq(isOpen ? null : ev.seq)}
                    className="flex w-full items-center justify-between gap-2 text-left"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="w-8 shrink-0 text-slate-500">#{ev.seq}</span>
                      <span className="w-8 shrink-0 text-slate-400">S{ev.step}</span>
                      <span className={`w-40 shrink-0 truncate font-semibold ${color}`}>
                        {ev.event_type}
                      </span>
                      <span className="truncate text-slate-300">{summary}</span>
                    </div>
                    <span className="shrink-0 text-[10px] text-slate-500">
                      {isOpen ? 'hide' : 'json'}
                    </span>
                  </button>
                  {isOpen && (
                    <pre className="mt-1.5 overflow-x-auto rounded border border-slate-800 bg-[#080B12] p-2 text-[10px] text-slate-300">
                      {JSON.stringify(ev.payload, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}

function summarizePayload(ev: EventRecord): string {
  const p = ev.payload;
  switch (ev.event_type) {
    case 'tools_routed':
      return `${p.mode} (${(p.selected as string[] | undefined)?.length ?? 0} tools, -${p.token_reduction_pct ?? 0}% tok)`;
    case 'kv_xray':
      return `${p.compaction_policy} · Hit ${(Number(p.prefix_hit_rate ?? 0) * 100).toFixed(1)}% · ${p.first_diff_reason}`;
    case 'tool_completed':
      return `${p.tool} (${p.latency_ms}ms)`;
    case 'tool_virtualized':
      return `${p.tool} [VIRTUALIZED FROM CHECKPOINT]`;
    case 'hook_decision':
      return `[${p.hook_name}:${p.action}] ${p.reason}`;
    case 'injection_blocked':
      return `${p.tool}: ${p.reason}`;
    case 'chaos_fault_injected':
      return `${p.tool} -> ${p.fault_type} (attempt ${p.attempt})`;
    case 'chaos_retry':
      return `${p.tool} backoff ${p.backoff_ms}ms -> attempt ${p.next_attempt}`;
    case 'hitl_waiting':
      return `Waiting approval for ${p.tool_name}`;
    case 'hitl_resolved':
      return `${p.tool}: ${p.approved ? (p.edited ? 'APPROVED_EDITED' : 'APPROVED') : 'REJECTED'}`;
    case 'llm_response':
      return `${p.mode_badge} (${p.prompt_tokens}+${p.completion_tokens} tok, ${p.latency_ms}ms)`;
    default:
      return JSON.stringify(p).slice(0, 120);
  }
}
