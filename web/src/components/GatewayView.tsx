import { useEffect, useState } from 'react';
import { Cpu, Activity, RefreshCw, Zap } from 'lucide-react';
import { api } from '../api';
import type { GatewayStatusPayload } from '../types';

export function GatewayView() {
  const [gw, setGw] = useState<GatewayStatusPayload | null>(null);
  const [probeMsg, setProbeMsg] = useState<string | null>(null);
  const [probing, setProbing] = useState(false);

  const refresh = async () => {
    try {
      const res = await api.getGatewayStatus();
      setGw(res);
    } catch (err) {
      setGw({
        online: false,
        gateway_url: 'http://127.0.0.1:8088',
        error: err instanceof Error ? err.message : String(err),
      });
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const handleProbe = async () => {
    setProbing(true);
    setProbeMsg(null);
    try {
      const res = await api.probeGateway();
      setGw(res);
      if (res.online) {
        setProbeMsg(
          `Fired ${res.probe_requests ?? 8} concurrent Singleflight requests (${res.probe_ok_count ?? 8} HTTP 200 OK). Coalesced total=${res.status?.singleflight_coalesced_total ?? 0}.`,
        );
      } else {
        setProbeMsg(res.error ?? 'Gateway sidecar is offline on :8088');
      }
    } catch (err) {
      setProbeMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setProbing(false);
    }
  };

  const st = gw?.status;
  const fmtMs = (v: number) => (Number.isFinite(v) ? v.toFixed(1) : '0.0');

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Cpu className="h-5 w-5 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Optional JDK 17 Non-Blocking NIO Gateway Sidecar (:8088)
              </h2>
              <p className="text-xs text-slate-400">
                Pure <code>java.nio.channels.Selector</code> + async <code>HttpClient</code> — Token Bucket, Singleflight, Circuit Breaker & SSE Ring Buffer.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`rounded-full px-3 py-1 font-mono text-xs font-semibold ${
                gw?.online
                  ? 'bg-emerald-500/15 text-emerald-300'
                  : 'bg-slate-800 text-slate-400'
              }`}
            >
              {gw?.online ? 'ONLINE (JDK17 NIO)' : 'STANDBY / NOT STARTED'}
            </span>
            <button
              type="button"
              onClick={() => void refresh()}
              className="rounded-lg border border-slate-700 bg-[#151C2C] p-2 text-slate-300 hover:text-cyan-300"
            >
              <RefreshCw className="h-4 w-4" />
            </button>
            <button
              type="button"
              disabled={probing}
              onClick={() => void handleProbe()}
              className="flex items-center gap-1.5 rounded-lg bg-cyan-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              <Zap className="h-3.5 w-3.5" />
              {probing ? 'Probing...' : 'Run 8x Singleflight Probe'}
            </button>
          </div>
        </div>

        {probeMsg && (
          <div className="mt-3 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-3 py-2 font-mono text-xs text-cyan-200">
            {probeMsg}
          </div>
        )}
      </div>

      {st && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-5">
          <MetricCard
            label="Total Requests"
            value={String(st.requests_total)}
            sub={`Active conns: ${st.active_connections}`}
          />
          <MetricCard
            label="Circuit Breaker"
            value={st.circuit_breaker_state}
            sub={`Trips: ${st.circuit_breaker_trips} · Rejected: ${st.circuit_rejected_total}`}
          />
          <MetricCard
            label="Singleflight Coalesced"
            value={String(st.singleflight_coalesced_total)}
            sub={`TTL Cache Hits: ${st.idempotency_cache_hits_total}`}
          />
          <MetricCard
            label="Token Bucket / SSE"
            value={`429: ${st.rate_limited_total}`}
            sub={`SSE Replays: ${st.sse_replayed_frames_total} frames`}
          />
          <MetricCard
            label="Latency P50 / P95 / P99"
            value={`${fmtMs(st.p50_ms)} / ${fmtMs(st.p95_ms)} / ${fmtMs(st.p99_ms)} ms`}
            valueClassName="text-xs xl:text-[13px] 2xl:text-sm tracking-tight truncate tabular-nums"
            sub={`Tenants: ${st.active_tenants} · Errors: ${st.upstream_errors_total}`}
          />
        </div>
      )}

      <div className="rounded-xl border border-slate-800 bg-[#0F141F] p-4">
        <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-amber-300">
          <Activity className="h-4 w-4" />
          Gateway Sidecar Quick-Start (Windows PowerShell)
        </div>
        <pre className="overflow-x-auto rounded-lg border border-slate-800 bg-[#080B12] p-3 font-mono text-xs text-slate-300">
{`# 1. Compile & run pure JDK 17 self-tests
powershell -ExecutionPolicy Bypass -File .\\gateway-java\\build.ps1

# 2. Launch NIO Gateway Sidecar on :8088 -> upstream FastAPI :8000
java -cp .\\gateway-java\\out io.liveharness.gateway.Main --port 8088 --upstream http://127.0.0.1:8000

# 3. Run real async concurrency & SSE Last-Event-ID benchmark
.\\.venv\\Scripts\\python.exe .\\scripts\\bench_gateway.py`}
        </pre>
      </div>
    </div>
  );
}

function MetricCard({
  label,
  value,
  sub,
  valueClassName = 'text-lg whitespace-nowrap tabular-nums',
}: {
  label: string;
  value: string;
  sub: string;
  valueClassName?: string;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-800 bg-[#0F141F] p-3.5">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className={`mt-1 font-mono font-bold text-cyan-300 ${valueClassName}`} title={value}>
        {value}
      </div>
      <div className="mt-0.5 truncate font-mono text-[10px] text-slate-500" title={sub}>
        {sub}
      </div>
    </div>
  );
}
