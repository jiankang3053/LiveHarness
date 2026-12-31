import { useEffect, useState } from 'react';
import {
  Activity,
  Award,
  Cpu,
  GitCompare,
  Plug,
  Server,
  Terminal,
} from 'lucide-react';
import { api } from './api';
import type { HarnessConfig, ProviderConfig, ProviderPresetMeta } from './types';
import { ComparatorView } from './components/ComparatorView';
import { EvalArenaView } from './components/EvalArenaView';
import { FlightControlView } from './components/FlightControlView';
import { GatewayView } from './components/GatewayView';
import { McpLabView } from './components/McpLabView';
import { ProviderModal } from './components/ProviderModal';

type TabId = 'flight' | 'compare' | 'mcp' | 'evals' | 'gateway';

const FALLBACK_CONFIG: HarnessConfig = {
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
  provider: {
    mode: 'testbed',
    preset: 'wire_testbed',
    base_url: 'local://wire-testbed/v1',
    model: 'liveharness-wire-v1',
    api_key: '',
    temperature: 0,
  },
  gateway_url: 'http://127.0.0.1:8088',
  use_gateway: false,
};

export function App() {
  const [tab, setTab] = useState<TabId>('flight');
  const [defaultConfig, setDefaultConfig] = useState<HarnessConfig>(FALLBACK_CONFIG);
  const [presets, setPresets] = useState<Record<string, ProviderPresetMeta>>({});
  const [isTestbed, setIsTestbed] = useState(true);
  const [gatewayOnline, setGatewayOnline] = useState(false);
  const [providerModalOpen, setProviderModalOpen] = useState(false);

  const syncDefaults = async () => {
    try {
      const [cfgRes, gwRes] = await Promise.all([api.getDefaults(), api.getGatewayStatus()]);
      setDefaultConfig(cfgRes.config);
      setPresets(cfgRes.presets);
      setIsTestbed(cfgRes.is_wire_testbed);
      setGatewayOnline(gwRes.online);
    } catch {
      // Keep fallback in unit tests or offline dev before backend starts
    }
  };

  useEffect(() => {
    void syncDefaults();
  }, []);

  const handlePatchConfig = async (
    runId: string | null,
    patch: Record<string, unknown>,
  ): Promise<HarnessConfig> => {
    const defRes = await api.updateDefaults(patch);
    setDefaultConfig(defRes.config);
    setIsTestbed(defRes.is_wire_testbed);
    if (runId) {
      const runRes = await api.patchRunConfig(runId, patch);
      return runRes.config;
    }
    return defRes.config;
  };

  const handleSaveProvider = async (updated: ProviderConfig) => {
    const res = await api.updateDefaults({ provider: updated });
    setDefaultConfig(res.config);
    setIsTestbed(res.is_wire_testbed);
  };

  const tabs: Array<{ id: TabId; label: string; icon: typeof Terminal }> = [
    { id: 'flight', label: 'Flight Control', icon: Terminal },
    { id: 'compare', label: 'A/B Fork Comparator', icon: GitCompare },
    { id: 'mcp', label: 'MCP & Tool Router Lab', icon: Server },
    { id: 'evals', label: 'Eval & Verifier Arena', icon: Award },
    { id: 'gateway', label: 'Java 17 NIO Gateway', icon: Cpu },
  ];

  return (
    <div className="min-h-screen bg-[#080B12] text-slate-100">
      {/* Top Studio Header */}
      <header className="sticky top-0 z-30 border-b border-slate-800/90 bg-[#0B0F19]/95 px-2.5 py-2.5 backdrop-blur 2xl:px-4">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-1.5 xl:flex-nowrap 2xl:gap-2.5">
          <div className="flex min-w-0 shrink-0 items-center gap-1.5 2xl:gap-2.5">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-cyan-400/40 bg-cyan-500/15 text-cyan-300 2xl:h-8 2xl:w-8">
              <Activity className="h-3.5 w-3.5 2xl:h-4 2xl:w-4" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 whitespace-nowrap">
                <h1 className="text-sm font-bold tracking-tight text-white">LiveHarness</h1>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">
                  Zero-LangChain
                </span>
              </div>
              <p className="hidden max-w-[215px] truncate text-[11px] text-slate-400 2xl:block">
                Event-Sourced Agent Harness · KV-Cache X-Ray · Stdio MCP · Objective Verifier
              </p>
            </div>
          </div>

          <nav className="flex flex-wrap items-center gap-0.5 xl:flex-nowrap 2xl:gap-1">
            {tabs.map((t) => {
              const Icon = t.icon;
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={`flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-1.5 py-1.5 text-[11px] font-medium transition 2xl:gap-1.5 2xl:px-2 2xl:text-xs ${
                    active
                      ? 'border border-cyan-400/40 bg-cyan-500/15 text-cyan-200'
                      : 'text-slate-400 hover:bg-slate-800/70 hover:text-slate-200'
                  }`}
                >
                  <Icon className="h-3 w-3 shrink-0 2xl:h-3.5 2xl:w-3.5" />
                  <span>{t.label}</span>
                </button>
              );
            })}
          </nav>

          <div className="flex shrink-0 items-center gap-1.5 whitespace-nowrap 2xl:gap-2">
            <button
              type="button"
              onClick={() => setTab('gateway')}
              className={`shrink-0 whitespace-nowrap rounded-full border px-2 py-1 font-mono text-[10px] 2xl:px-2.5 2xl:text-[11px] ${
                gatewayOnline
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-700 bg-[#121826] text-slate-400'
              }`}
            >
              NIO :8088 {gatewayOnline ? 'Online' : 'Standby'}
            </button>

            <button
              type="button"
              onClick={() => setProviderModalOpen(true)}
              title={
                isTestbed
                  ? 'LOCAL WIRE TESTBED (Zero-Key)'
                  : `LIVE LLM: ${defaultConfig.provider.preset}/${defaultConfig.provider.model}`
              }
              className={`flex max-w-[215px] shrink-0 items-center gap-1 whitespace-nowrap rounded-full border px-2 py-1 font-mono text-[10px] font-semibold transition 2xl:max-w-[240px] 2xl:gap-1.5 2xl:px-2.5 2xl:text-[11px] ${
                isTestbed
                  ? 'border-amber-400/50 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25'
                  : 'border-emerald-400/50 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25'
              }`}
            >
              <Plug className="h-3 w-3 shrink-0" />
              <span className="truncate">
                {isTestbed
                  ? 'LOCAL WIRE TESTBED (Zero-Key)'
                  : `LIVE LLM: ${defaultConfig.provider.preset}/${defaultConfig.provider.model}`}
              </span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-[1600px] p-4">
        {tab === 'flight' && (
          <FlightControlView defaultConfig={defaultConfig} onPatchConfig={handlePatchConfig} />
        )}
        {tab === 'compare' && <ComparatorView />}
        {tab === 'mcp' && <McpLabView />}
        {tab === 'evals' && <EvalArenaView currentMode={isTestbed ? 'testbed' : 'live'} />}
        {tab === 'gateway' && <GatewayView />}
      </main>

      {providerModalOpen && (
        <ProviderModal
          open={providerModalOpen}
          provider={defaultConfig.provider}
          presets={presets}
          onClose={() => setProviderModalOpen(false)}
          onSave={handleSaveProvider}
        />
      )}
    </div>
  );
}

export default App;
