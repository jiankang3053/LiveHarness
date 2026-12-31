package io.liveharness.gateway;

import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Supplier;

/**
 * Idempotency-Key + Singleflight in-flight CompletableFuture coalescing with bounded TTL cache.
 */
public final class SingleflightRegistry<T> {

    public static final class ExecutionResult<T> {
        public final T value;
        public final boolean coalesced;
        public final boolean cacheHit;

        public ExecutionResult(T value, boolean coalesced, boolean cacheHit) {
            this.value = value;
            this.coalesced = coalesced;
            this.cacheHit = cacheHit;
        }
    }

    private static final class CacheEntry<T> {
        final T value;
        final long expiresAtMs;

        CacheEntry(T value, long expiresAtMs) {
            this.value = value;
            this.expiresAtMs = expiresAtMs;
        }
    }

    private final long cacheTtlMs;
    private final int maxCacheEntries;
    private final ConcurrentHashMap<String, CompletableFuture<T>> inFlight = new ConcurrentHashMap<>();
    private final Map<String, CacheEntry<T>> ttlCache;

    public SingleflightRegistry(long cacheTtlMs, int maxCacheEntries) {
        this.cacheTtlMs = Math.max(100L, cacheTtlMs);
        this.maxCacheEntries = Math.max(16, maxCacheEntries);
        this.ttlCache = new LinkedHashMap<>(64, 0.75f, true);
    }

    public CompletableFuture<ExecutionResult<T>> execute(
            String key,
            Supplier<CompletableFuture<T>> leaderSupplier,
            java.util.function.Predicate<T> cacheablePredicate) {
        long now = System.currentTimeMillis();
        synchronized (ttlCache) {
            CacheEntry<T> cached = ttlCache.get(key);
            if (cached != null) {
                if (cached.expiresAtMs >= now) {
                    return CompletableFuture.completedFuture(new ExecutionResult<>(cached.value, false, true));
                }
                ttlCache.remove(key);
            }
        }

        CompletableFuture<T> freshFuture = new CompletableFuture<>();
        CompletableFuture<T> existing = inFlight.putIfAbsent(key, freshFuture);
        if (existing != null) {
            return existing.thenApply(val -> new ExecutionResult<>(val, true, false));
        }

        try {
            CompletableFuture<T> work = leaderSupplier.get();
            work.whenComplete((res, err) -> {
                inFlight.remove(key, freshFuture);
                if (err != null) {
                    freshFuture.completeExceptionally(err);
                    return;
                }
                if (res != null && cacheablePredicate.test(res)) {
                    putCache(key, res);
                }
                freshFuture.complete(res);
            });
        } catch (Throwable ex) {
            inFlight.remove(key, freshFuture);
            freshFuture.completeExceptionally(ex);
        }

        return freshFuture.thenApply(val -> new ExecutionResult<>(val, false, false));
    }

    private void putCache(String key, T value) {
        long expires = System.currentTimeMillis() + cacheTtlMs;
        synchronized (ttlCache) {
            ttlCache.put(key, new CacheEntry<>(value, expires));
            if (ttlCache.size() > maxCacheEntries) {
                Iterator<String> it = ttlCache.keySet().iterator();
                if (it.hasNext()) {
                    it.next();
                    it.remove();
                }
            }
        }
    }

    public int inFlightCount() {
        return inFlight.size();
    }

    public int cacheSize() {
        synchronized (ttlCache) {
            return ttlCache.size();
        }
    }
}
