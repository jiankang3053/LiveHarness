package io.liveharness.gateway;

import java.util.concurrent.ConcurrentHashMap;

/**
 * Multi-tenant nanosecond-precision Token Bucket rate limiter keyed by X-Tenant-Id.
 */
public final class TokenBucketLimiter {

    public static final class AcquireResult {
        public final boolean allowed;
        public final double remainingTokens;
        public final long retryAfterMs;

        public AcquireResult(boolean allowed, double remainingTokens, long retryAfterMs) {
            this.allowed = allowed;
            this.remainingTokens = remainingTokens;
            this.retryAfterMs = retryAfterMs;
        }
    }

    private static final class Bucket {
        double tokens;
        long lastRefillNanos;

        Bucket(double burst, long nowNanos) {
            this.tokens = burst;
            this.lastRefillNanos = nowNanos;
        }
    }

    private final double refillPerSec;
    private final double burstCapacity;
    private final ConcurrentHashMap<String, Bucket> buckets = new ConcurrentHashMap<>();

    public TokenBucketLimiter(double refillPerSec, double burstCapacity) {
        this.refillPerSec = Math.max(0.1, refillPerSec);
        this.burstCapacity = Math.max(1.0, burstCapacity);
    }

    public AcquireResult tryAcquire(String tenantId) {
        String key = (tenantId == null || tenantId.isBlank()) ? "default" : tenantId.trim();
        long now = System.nanoTime();
        Bucket bucket = buckets.computeIfAbsent(key, k -> new Bucket(burstCapacity, now));
        synchronized (bucket) {
            long elapsedNanos = Math.max(0L, now - bucket.lastRefillNanos);
            double added = (elapsedNanos / 1_000_000_000.0) * refillPerSec;
            bucket.tokens = Math.min(burstCapacity, bucket.tokens + added);
            bucket.lastRefillNanos = now;

            if (bucket.tokens >= 1.0) {
                bucket.tokens -= 1.0;
                return new AcquireResult(true, bucket.tokens, 0L);
            }
            double deficit = 1.0 - bucket.tokens;
            long retryMs = Math.max(1L, (long) Math.ceil((deficit / refillPerSec) * 1000.0));
            return new AcquireResult(false, bucket.tokens, retryMs);
        }
    }

    public int activeTenants() {
        return buckets.size();
    }

    public void reset() {
        buckets.clear();
    }
}
