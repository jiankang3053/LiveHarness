import { useEffect, useState } from 'react';
import { X, Plug, ShieldAlert, CheckCircle2, AlertCircle } from 'lucide-react';
import type { ProviderConfig, ProviderPreset, ProviderPresetMeta } from '../types';
import { api } from '../api';

interface ProviderModalProps {
  open: boolean;
  provider: ProviderConfig;
  presets: Record<string, ProviderPresetMeta>;
  onClose: () => void;
  onSave: (updated: ProviderConfig) => Promise<void>;
}

const PRESET_ORDER: ProviderPreset[] = ['wire_testbed', 'deepseek', 'qwen', 'kimi', 'openai', 'custom'];

export function ProviderModal({ open, provider, presets, onClose, onSave }: ProviderModalProps) {
  const [draft, setDraft] = useState<ProviderConfig>(provider);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);

  useEffect(() => {
    if (open) {
      setDraft(provider);
      setTestResult(null);
    }
  }, [open, provider]);

  if (!open) return null;

  const selectPreset = (preset: ProviderPreset) => {
    const meta = presets[preset];
    setDraft((prev) => ({
      ...prev,
      preset,
      mode: preset === 'wire_testbed' ? 'testbed' : 'live',
      base_url: meta?.base_url ?? prev.base_url,
      model: meta?.model ?? prev.model,
    }));
    setTestResult(null);
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.testProvider(draft);
      setTestResult({ ok: res.ok, message: res.message });
    } catch (err) {
      setTestResult({ ok: false, message: err instanceof Error ? err.message : String(err) });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(draft);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="w-full max-w-2xl rounded-xl border border-slate-700/80 bg-[#0F141F] shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Plug className="h-5 w-5 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">LLM Provider & Wire Mode Configuration</h2>
              <p className="text-xs text-slate-400">
                Switch seamlessly between Zero-Key Local HTTP/SSE Wire Testbed and Live BYOK OpenAI-compatible APIs.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          <div>
            <label className="mb-2 block text-xs font-medium uppercase tracking-wider text-slate-400">
              Provider Preset
            </label>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {PRESET_ORDER.map((key) => {
                const active = draft.preset === key;
                const label = presets[key]?.label ?? key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => selectPreset(key)}
                    className={`rounded-lg border px-3 py-2 text-left text-xs transition ${
                      active
                        ? 'border-cyan-400/70 bg-cyan-500/10 text-cyan-200'
                        : 'border-slate-800 bg-[#151C2C] text-slate-300 hover:border-slate-700'
                    }`}
                  >
                    <div className="font-semibold capitalize">{key.replace('_', ' ')}</div>
                    <div className="truncate text-[11px] text-slate-400">{label}</div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-slate-400">Execution Mode</label>
              <select
                value={draft.mode}
                onChange={(e) =>
                  setDraft((p) => ({ ...p, mode: e.target.value as 'testbed' | 'live' }))
                }
                className="w-full rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
              >
                <option value="testbed">LOCAL WIRE TESTBED (Zero-Key)</option>
                <option value="live">LIVE LLM API (BYOK)</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Model ID</label>
              <input
                type="text"
                value={draft.model}
                onChange={(e) => setDraft((p) => ({ ...p, model: e.target.value }))}
                className="w-full rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-slate-400">OpenAI-Compatible Base URL</label>
              <input
                type="text"
                value={draft.base_url}
                onChange={(e) => setDraft((p) => ({ ...p, base_url: e.target.value }))}
                className="w-full rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">API Key (never written to SQLite)</label>
              <input
                type="password"
                placeholder={draft.mode === 'testbed' ? 'Not needed in Testbed mode' : 'sk-...'}
                value={draft.api_key}
                onChange={(e) => setDraft((p) => ({ ...p, api_key: e.target.value }))}
                className="w-full rounded-lg border border-slate-700 bg-[#151C2C] px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
              />
            </div>
          </div>

          {draft.mode === 'live' && !draft.api_key && (
            <div className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
              <ShieldAlert className="h-4 w-4 shrink-0 text-amber-400" />
              <span>Without an API key, LiveHarness automatically falls back to Local Wire Testbed and labels runs explicitly.</span>
            </div>
          )}

          {testResult && (
            <div
              className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
                testResult.ok
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
                  : 'border-rose-500/40 bg-rose-500/10 text-rose-200'
              }`}
            >
              {testResult.ok ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
              ) : (
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              )}
              <span className="font-mono">{testResult.message}</span>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between border-t border-slate-800 px-5 py-3.5">
          <button
            type="button"
            onClick={handleTest}
            disabled={testing}
            className="rounded-lg border border-slate-700 bg-[#151C2C] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-cyan-500/60 hover:text-cyan-200 disabled:opacity-50"
          >
            {testing ? 'Probing...' : 'Test Connection'}
          </button>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-3.5 py-2 text-xs text-slate-400 hover:text-slate-200"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleSave}
              disabled={saving}
              className="rounded-lg bg-cyan-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              {saving ? 'Saving...' : 'Apply Provider Config'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
