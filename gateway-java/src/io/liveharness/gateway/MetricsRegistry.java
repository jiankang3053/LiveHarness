package io.liveharness.gateway;

import java.util.Arrays;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Thread-safe gateway telemetry & latency percentile tracker (/gateway/status + Prometheus /metrics).
 */
public final class MetricsRegistry {

    private final long startedAtMs = System.currentTimeMillis();

    public final AtomicLong requestsTotal = new AtomicLong();
    public final AtomicInteger activeConnections = new AtomicInteger();
    public final AtomicLong rateLimitedTotal = new AtomicLong();
    public final AtomicLong circuitRejectedTotal = new AtomicLong();
    public final AtomicLong singleflightCoalescedTotal = new AtomicLong();
    public final AtomicLong idempotencyCacheHitsTotal = new AtomicLong();
    public final AtomicLong upstreamErrorsTotal = new AtomicLong();
    public final AtomicLong sseReplaysTotal = new AtomicLong();
    public final AtomicLong sseReplayedFramesTotal = new AtomicLong();

    private static final int SAMPLE_WINDOW = 4096;
    private final long[] latencyUsSamples = new long[SAMPLE_WINDOW];
    private int sampleCursor = 0;
    private int sampleCount = 0;

    public synchronized void recordLatencyNanos(long nanos) {
        long us = Math.max(1L, nanos / 1_000L);
        latencyUsSamples[sampleCursor] = us;
        sampleCursor = (sampleCursor + 1) % SAMPLE_WINDOW;
        if (sampleCount < SAMPLE_WINDOW) {
            sampleCount++;
        }
    }

    public synchronized double[] percentilesMs() {
        if (sampleCount == 0) {
            return new double[] {0.0, 0.0, 0.0};
        }
        long[] copy = Arrays.copyOf(latencyUsSamples, sampleCount);
        Arrays.sort(copy);
        double p50 = copy[(int) (copy.length * 0.50)] / 1000.0;
        double p95 = copy[Math.min(copy.length - 1, (int) (copy.length * 0.95))] / 1000.0;
        double p99 = copy[Math.min(copy.length - 1, (int) (copy.length * 0.99))] / 1000.0;
        return new double[] {round3(p50), round3(p95), round3(p99)};
    }

    private static double round3(double v) {
        return Math.round(v * 1000.0) / 1000.0;
    }

    public String toStatusJson(
            CircuitBreaker breaker,
            TokenBucketLimiter limiter,
            SingleflightRegistry<?> singleflight,
            SseEventRingBuffer sseBuffer) {
        double[] pct = percentilesMs();
        long uptime = System.currentTimeMillis() - startedAtMs;
        return "{"
                + "\"engine\":\"JDK17_NIO_SELECTOR\","
                + "\"uptime_ms\":" + uptime + ","
                + "\"requests_total\":" + requestsTotal.get() + ","
                + "\"active_connections\":" + activeConnections.get() + ","
                + "\"active_tenants\":" + limiter.activeTenants() + ","
                + "\"rate_limited_total\":" + rateLimitedTotal.get() + ","
                + "\"circuit_breaker_state\":\"" + breaker.getState().name() + "\","
                + "\"circuit_breaker_trips\":" + breaker.getTripCount() + ","
                + "\"circuit_rejected_total\":" + circuitRejectedTotal.get() + ","
                + "\"singleflight_coalesced_total\":" + singleflightCoalescedTotal.get() + ","
                + "\"singleflight_inflight\":" + singleflight.inFlightCount() + ","
                + "\"idempotency_cache_hits_total\":" + idempotencyCacheHitsTotal.get() + ","
                + "\"idempotency_cache_entries\":" + singleflight.cacheSize() + ","
                + "\"upstream_errors_total\":" + upstreamErrorsTotal.get() + ","
                + "\"sse_replays_total\":" + sseReplaysTotal.get() + ","
                + "\"sse_replayed_frames_total\":" + sseReplayedFramesTotal.get() + ","
                + "\"sse_buffered_streams\":" + sseBuffer.bufferedStreams() + ","
                + "\"sse_buffered_frames\":" + sseBuffer.totalBufferedFrames() + ","
                + "\"p50_ms\":" + pct[0] + ","
                + "\"p95_ms\":" + pct[1] + ","
                + "\"p99_ms\":" + pct[2]
                + "}";
    }

    public String toPrometheusText(CircuitBreaker breaker) {
        double[] pct = percentilesMs();
        int cbOpen = breaker.getState() == CircuitBreaker.State.OPEN ? 1 : 0;
        return ""
                + "# TYPE liveharness_gateway_requests_total counter\n"
                + "liveharness_gateway_requests_total " + requestsTotal.get() + "\n"
                + "# TYPE liveharness_gateway_rate_limited_total counter\n"
                + "liveharness_gateway_rate_limited_total " + rateLimitedTotal.get() + "\n"
                + "# TYPE liveharness_gateway_singleflight_coalesced_total counter\n"
                + "liveharness_gateway_singleflight_coalesced_total " + singleflightCoalescedTotal.get() + "\n"
                + "# TYPE liveharness_gateway_idempotency_cache_hits_total counter\n"
                + "liveharness_gateway_idempotency_cache_hits_total " + idempotencyCacheHitsTotal.get() + "\n"
                + "# TYPE liveharness_gateway_circuit_breaker_open gauge\n"
                + "liveharness_gateway_circuit_breaker_open " + cbOpen + "\n"
                + "# TYPE liveharness_gateway_sse_replayed_frames_total counter\n"
                + "liveharness_gateway_sse_replayed_frames_total " + sseReplayedFramesTotal.get() + "\n"
                + "# TYPE liveharness_gateway_latency_ms summary\n"
                + "liveharness_gateway_latency_ms{quantile=\"0.5\"} " + pct[0] + "\n"
                + "liveharness_gateway_latency_ms{quantile=\"0.95\"} " + pct[1] + "\n"
                + "liveharness_gateway_latency_ms{quantile=\"0.99\"} " + pct[2] + "\n";
    }
}
