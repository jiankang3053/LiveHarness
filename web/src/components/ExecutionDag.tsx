import { GitBranch, Layers } from 'lucide-react';
import type { CheckpointRecord, EventRecord, RunRecord } from '../types';

interface StepSummary {
  step: number;
  label: string;
  tools: string[];
  hasHookBlock: boolean;
  hasSchemaHeal: boolean;
  hasChaos: boolean;
  hasHitl: boolean;
  hasVerify: boolean;
  hasBreaker: boolean;
  tokens: number;
  kvHitRate: number;
  seqEnd: number;
  events: EventRecord[];
}

interface ExecutionDagProps {
  run: RunRecord | null;
  events: EventRecord[];
  checkpoints: CheckpointRecord[];
  selectedStep: number | null;
  onSelectStep: (step: number) => void;
  onForkFromStep: (step: number) => void;
}

export function ExecutionDag({
  run,
  events,
  checkpoints,
  selectedStep,
  onSelectStep,
  onForkFromStep,
}: ExecutionDagProps) {
  if (!run) {
    return (
      <div className="flex h-52 items-center justify-center rounded-xl border border-dashed border-slate-800 bg-[#0F141F] text-xs text-slate-500">
        Select or launch a run to inspect the Event-Sourced Execution DAG & Time-Travel Checkpoints.
      </div>
    );
  }

  const byStep = new Map<number, EventRecord[]>();
  for (const ev of events) {
    const arr = byStep.get(ev.step) ?? [];
    arr.push(ev);
    byStep.set(ev.step, arr);
  }

  const stepNums = Array.from(byStep.keys()).sort((a, b) => a - b);
  const nodes: StepSummary[] = stepNums.map((step) => {
    const evs = byStep.get(step) ?? [];
    const tools = evs
      .filter((e) => e.event_type === 'tool_completed' || e.event_type === 'tool_virtualized')
      .map((e) => String(e.payload.tool ?? 'tool'));
    const llmEv = evs.find((e) => e.event_type === 'llm_response');
    const kvEv = evs.find((e) => e.event_type === 'kv_xray');
    const hasPlan = evs.some((e) => e.event_type === 'plan_created');
    const hasVerify = evs.some((e) => e.event_type === 'verify_completed');
    const hasHookBlock = evs.some((e) => e.event_type === 'injection_blocked');
    const hasSchemaHeal = evs.some(
      (e) => e.event_type === 'hook_decision' && e.payload.action === 'heal',
    );
    const hasChaos = evs.some((e) => e.event_type === 'chaos_fault_injected');
    const hasHitl = evs.some((e) => e.event_type === 'hitl_waiting');
    const hasBreaker = evs.some((e) => e.event_type === 'circuit_breaker_tripped');

    const tokens = llmEv
      ? Number(llmEv.payload.prompt_tokens ?? 0) + Number(llmEv.payload.completion_tokens ?? 0)
      : 0;
    const kvHitRate = kvEv ? Number(kvEv.payload.prefix_hit_rate ?? 0) : 0;
    const seqEnd = evs.length > 0 ? evs[evs.length - 1].seq : 0;

    let label = `Step ${step}`;
    if (step === 0) label = hasPlan ? 'PLAN' : 'INIT';
    else if (tools.length > 0) label = tools[0];
    else if (hasVerify) label = 'VERIFY + DONE';
    else if (evs.some((e) => e.event_type === 'run_completed')) label = 'FINAL ANSWER';

    return {
      step,
      label,
      tools,
      hasHookBlock,
      hasSchemaHeal,
      hasChaos,
      hasHitl,
      hasVerify,
      hasBreaker,
      tokens,
      kvHitRate,
      seqEnd,
      events: evs,
    };
  });

  const activeStep = selectedStep ?? (nodes.length > 0 ? nodes[nodes.length - 1].step : 0);
  const activeNode = nodes.find((n) => n.step === activeStep) ?? nodes[0];
  const hasCheckpoint = checkpoints.some((c) => c.step === activeStep);

  const nodeW = 152;
  const nodeH = 74;
  const gapX = 34;
  const svgW = Math.max(540, nodes.length * (nodeW + gapX) + 40);
  const svgH = 122;

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Layers className="h-4 w-4 text-violet-400" />
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
            Execution DAG & Checkpoints
          </h3>
          {run.parent_run_id && (
            <span className="flex items-center gap-1 rounded border border-violet-500/40 bg-violet-500/15 px-2 py-0.5 font-mono text-[10px] text-violet-200">
              <GitBranch className="h-3 w-3" />
              Forked from {run.parent_run_id.slice(-6)} @ S{run.forked_from_step}
            </span>
          )}
        </div>
        <span className="font-mono text-[11px] text-slate-400">
          {checkpoints.length} checkpoints · click node to inspect or fork
        </span>
      </div>

      {/* Horizontal Interactive SVG DAG */}
      <div className="overflow-x-auto rounded-lg border border-slate-800/80 bg-[#090D16] p-2">
        <svg width={svgW} height={svgH} className="block">
          <defs>
            <marker
              id="dag-arrow"
              markerWidth="7"
              markerHeight="7"
              refX="6"
              refY="3.5"
              orient="auto"
            >
              <polygon points="0 0, 7 3.5, 0 7" fill="#475569" />
            </marker>
          </defs>
          {nodes.map((node, idx) => {
            const x = 18 + idx * (nodeW + gapX);
            const y = 22;
            const isSelected = node.step === activeStep;
            const isForkOrigin =
              run.forked_from_step !== null && node.step === run.forked_from_step;

            let stroke = isSelected ? '#22D3EE' : '#263248';
            if (node.hasBreaker || node.hasHookBlock) stroke = isSelected ? '#FB7185' : '#E11D48';
            else if (node.hasChaos || node.hasSchemaHeal || node.hasHitl)
              stroke = isSelected ? '#FBBF24' : '#D97706';
            else if (isForkOrigin) stroke = '#A78BFA';

            return (
              <g key={node.step}>
                {idx > 0 && (
                  <line
                    x1={x - gapX + 2}
                    y1={y + nodeH / 2}
                    x2={x - 3}
                    y2={y + nodeH / 2}
                    stroke="#475569"
                    strokeWidth={1.75}
                    markerEnd="url(#dag-arrow)"
                  />
                )}
                <g
                  onClick={() => onSelectStep(node.step)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectStep(node.step);
                    }
                  }}
                  aria-label={`Inspect Step ${node.step}`}
                  className="cursor-pointer"
                  role="button"
                  tabIndex={0}
                >
                  <rect
                    x={x}
                    y={y}
                    width={nodeW}
                    height={nodeH}
                    rx={10}
                    fill={isSelected ? '#152238' : '#101726'}
                    stroke={stroke}
                    strokeWidth={isSelected ? 2 : 1.25}
                  />
                  <text
                    x={x + 10}
                    y={y + 18}
                    fill="#94A3B8"
                    fontSize={10}
                    fontFamily="ui-monospace, monospace"
                  >
                    {node.step === 0 ? 'S0' : `STEP ${node.step}`} · #{node.seqEnd}
                  </text>
                  <text
                    x={x + 10}
                    y={y + 38}
                    fill="#F1F5F9"
                    fontSize={11.5}
                    fontWeight={600}
                    fontFamily="ui-monospace, monospace"
                  >
                    {node.label.length > 18 ? `${node.label.slice(0, 17)}…` : node.label}
                  </text>
                  <text
                    x={x + 10}
                    y={y + 57}
                    fill="#22D3EE"
                    fontSize={10}
                    fontFamily="ui-monospace, monospace"
                  >
                    {node.tokens > 0 ? `${node.tokens} tok` : 'init'} · KV {(node.kvHitRate * 100).toFixed(0)}%
                  </text>
                  {/* Semantic indicator badge */}
                  {(node.hasHookBlock || node.hasChaos || node.hasSchemaHeal || node.hasHitl) && (
                    <circle
                      cx={x + nodeW - 12}
                      cy={y + 14}
                      r={4.5}
                      fill={node.hasHookBlock ? '#F43F5E' : '#F59E0B'}
                    />
                  )}
                </g>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Selected Step Inspector + 1-Click Time-Travel Fork */}
      {activeNode && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-[#121826] px-3 py-2.5 text-xs">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-cyan-300">
                Step {activeNode.step} Inspector
              </span>
              {activeNode.tools.map((t, i) => (
                <span
                  key={`${t}-${i}`}
                  className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300"
                >
                  {t}
                </span>
              ))}
              {activeNode.hasSchemaHeal && (
                <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-200">
                  SchemaGuard Heal
                </span>
              )}
              {activeNode.hasHookBlock && (
                <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px] text-rose-200">
                  Injection Blocked
                </span>
              )}
              {activeNode.hasChaos && (
                <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-200">
                  Chaos Fault/Retry
                </span>
              )}
            </div>
            <div className="font-mono text-[11px] text-slate-400">
              {activeNode.events.length} events · KV Hit {(activeNode.kvHitRate * 100).toFixed(1)}% ·{' '}
              {hasCheckpoint ? 'Checkpoint persisted (side-effects virtualizable)' : 'No checkpoint yet'}
            </div>
          </div>

          <button
            type="button"
            disabled={!hasCheckpoint && activeNode.step !== 0}
            onClick={() => onForkFromStep(activeNode.step)}
            className="flex items-center gap-1.5 rounded-lg border border-violet-400/50 bg-violet-500/15 px-3 py-1.5 text-xs font-semibold text-violet-200 transition hover:bg-violet-500/25 disabled:opacity-40"
          >
            <GitBranch className="h-3.5 w-3.5" />
            Fork from Step {activeNode.step} (with Right-Rail Config)
          </button>
        </div>
      )}
    </div>
  );
}
