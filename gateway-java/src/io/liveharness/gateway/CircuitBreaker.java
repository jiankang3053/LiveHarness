package io.liveharness.gateway;

import java.util.ArrayDeque;
import java.util.Deque;

/**
 * Thread-safe 3-state (CLOSED / OPEN / HALF_OPEN) sliding-window Circuit Breaker.
 */
public final class CircuitBreaker {

    public enum State {
        CLOSED,
        OPEN,
        HALF_OPEN
    }

    private final int failureThreshold;
    private final long windowMs;
    private final long openDurationMs;

    private State state = State.CLOSED;
    private final Deque<Long> failureTimestamps = new ArrayDeque<>();
    private long openedAtMs = 0L;
    private boolean halfOpenProbeInFlight = false;
    private long tripCount = 0L;

    public CircuitBreaker(int failureThreshold, long windowMs, long openDurationMs) {
        this.failureThreshold = Math.max(1, failureThreshold);
        this.windowMs = Math.max(100L, windowMs);
        this.openDurationMs = Math.max(100L, openDurationMs);
    }

    public synchronized boolean allowRequest() {
        long now = System.currentTimeMillis();
        if (state == State.CLOSED) {
            return true;
        }
        if (state == State.OPEN) {
            if (now - openedAtMs >= openDurationMs) {
                state = State.HALF_OPEN;
                halfOpenProbeInFlight = true;
                return true;
            }
            return false;
        }
        // HALF_OPEN: allow single probe at a time
        if (!halfOpenProbeInFlight) {
            halfOpenProbeInFlight = true;
            return true;
        }
        return false;
    }

    public synchronized void recordSuccess() {
        if (state == State.HALF_OPEN) {
            state = State.CLOSED;
            failureTimestamps.clear();
            halfOpenProbeInFlight = false;
        } else if (state == State.CLOSED) {
            pruneOld(System.currentTimeMillis());
        }
    }

    public synchronized void recordFailure() {
        long now = System.currentTimeMillis();
        if (state == State.HALF_OPEN) {
            tripOpen(now);
            return;
        }
        if (state == State.OPEN) {
            return;
        }
        pruneOld(now);
        failureTimestamps.addLast(now);
        if (failureTimestamps.size() >= failureThreshold) {
            tripOpen(now);
        }
    }

    private void tripOpen(long now) {
        state = State.OPEN;
        openedAtMs = now;
        halfOpenProbeInFlight = false;
        tripCount++;
    }

    private void pruneOld(long now) {
        long cutoff = now - windowMs;
        while (!failureTimestamps.isEmpty() && failureTimestamps.peekFirst() < cutoff) {
            failureTimestamps.pollFirst();
        }
    }

    public synchronized State getState() {
        return state;
    }

    public synchronized int recentFailures() {
        pruneOld(System.currentTimeMillis());
        return failureTimestamps.size();
    }

    public synchronized long getTripCount() {
        return tripCount;
    }

    public synchronized void reset() {
        state = State.CLOSED;
        failureTimestamps.clear();
        openedAtMs = 0L;
        halfOpenProbeInFlight = false;
    }
}
