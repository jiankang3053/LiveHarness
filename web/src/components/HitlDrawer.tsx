import { useEffect, useState } from 'react';
import { ShieldAlert, Check, XCircle, Edit3 } from 'lucide-react';
import type { HitlPendingRequest } from '../types';
import { api } from '../api';

interface HitlDrawerProps {
  requests: HitlPendingRequest[];
  onResolved: () => void;
}

export function HitlDrawer({ requests, onResolved }: HitlDrawerProps) {
  const active = requests[0];
  const [argsJson, setArgsJson] = useState('');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (active) {
      setArgsJson(JSON.stringify(active.arguments, null, 2));
      setReason('');
      setError(null);
    }
  }, [active?.approval_id]);

  if (!active) return null;

  let parsedArgs: Record<string, unknown> | null = null;
  let parseErr: string | null = null;
  try {
    const val = JSON.parse(argsJson);
    if (val && typeof val === 'object' && !Array.isArray(val)) {
      parsedArgs = val as Record<string, unknown>;
    } else {
      parseErr = 'Arguments must be a JSON object';
    }
  } catch (e) {
    parseErr = e instanceof Error ? e.message : 'Invalid JSON';
  }

  const handleDecision = async (action: 'approve' | 'reject', withEdits: boolean) => {
    setError(null);
    if (action === 'approve' && withEdits && !parsedArgs) {
      setError(parseErr ?? 'Fix JSON errors before approving edits.');
      return;
    }
    setSubmitting(true);
    try {
      await api.resolveHitl(active.run_id, active.approval_id, {
        action,
        edited_arguments: action === 'approve' && withEdits && parsedArgs ? parsedArgs : undefined,
        reason: reason.trim() || undefined,
      });
      onResolved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="rounded-xl border-2 border-amber-400/70 bg-amber-950/20 p-4 shadow-lg">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-5 w-5 text-amber-400 animate-pulse" />
          <div>
            <h3 className="text-sm font-semibold text-amber-200">
              HITL Approval Required — Step {active.step}: <code className="font-mono text-white">{active.tool_name}</code>
            </h3>
            <p className="text-xs text-amber-300/80">{active.risk_reason}</p>
          </div>
        </div>
        <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] text-amber-200">
          ID: {active.approval_id}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div>
          <div className="mb-1 flex items-center justify-between text-[11px] text-slate-300">
            <span className="flex items-center gap-1">
              <Edit3 className="h-3 w-3 text-cyan-400" /> Live JSON Arguments Editor
            </span>
            {parseErr ? (
              <span className="font-mono text-rose-400">{parseErr}</span>
            ) : (
              <span className="font-mono text-emerald-400">Valid JSON Object</span>
            )}
          </div>
          <textarea
            aria-label="HITL JSON Arguments Editor"
            rows={5}
            value={argsJson}
            onChange={(e) => setArgsJson(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-[#080B12] p-2.5 font-mono text-xs text-cyan-100 focus:border-amber-400 focus:outline-none"
          />
        </div>

        <div className="flex flex-col justify-between gap-2">
          <div>
            <label className="mb-1 block text-[11px] text-slate-300">
              Operator Note / Rejection Reason (optional)
            </label>
            <input
              type="text"
              placeholder="e.g. Verified target version v2.4.0 after canary check"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-[#080B12] px-3 py-2 text-xs text-slate-100 focus:border-amber-400 focus:outline-none"
            />
          </div>

          {error && (
            <div className="rounded border border-rose-500/40 bg-rose-500/15 px-2.5 py-1.5 font-mono text-[11px] text-rose-200">
              {error}
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={submitting}
              onClick={() => handleDecision('approve', false)}
              className="flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" /> Approve Original
            </button>
            <button
              type="button"
              disabled={submitting || !!parseErr}
              onClick={() => handleDecision('approve', true)}
              className="flex items-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              <Edit3 className="h-3.5 w-3.5" /> Approve with Edits
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={() => handleDecision('reject', false)}
              className="flex items-center gap-1.5 rounded-lg border border-rose-500/60 bg-rose-500/15 px-3 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/25 disabled:opacity-50"
            >
              <XCircle className="h-3.5 w-3.5" /> Reject
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
