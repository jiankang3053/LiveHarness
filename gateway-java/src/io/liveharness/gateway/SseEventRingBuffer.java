package io.liveharness.gateway;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Per-stream bounded SSE frame ring buffer enabling fast Last-Event-ID reconnection replay.
 */
public final class SseEventRingBuffer {

    public static final class SseFrame {
        public final long id;
        public final String eventType;
        public final String rawText;

        public SseFrame(long id, String eventType, String rawText) {
            this.id = id;
            this.eventType = eventType;
            this.rawText = rawText;
        }
    }

    private final int maxFramesPerStream;
    private final ConcurrentHashMap<String, Deque<SseFrame>> streams = new ConcurrentHashMap<>();

    public SseEventRingBuffer(int maxFramesPerStream) {
        this.maxFramesPerStream = Math.max(16, maxFramesPerStream);
    }

    public void recordFrame(String streamId, long id, String eventType, String rawText) {
        Deque<SseFrame> dq = streams.computeIfAbsent(streamId, k -> new ArrayDeque<>());
        synchronized (dq) {
            // Avoid duplicate IDs if re-observed
            if (!dq.isEmpty() && dq.peekLast().id >= id) {
                return;
            }
            dq.addLast(new SseFrame(id, eventType, rawText));
            while (dq.size() > maxFramesPerStream) {
                dq.pollFirst();
            }
        }
    }

    public List<SseFrame> replayAfter(String streamId, long lastEventId) {
        Deque<SseFrame> dq = streams.get(streamId);
        if (dq == null) {
            return List.of();
        }
        List<SseFrame> out = new ArrayList<>();
        synchronized (dq) {
            for (SseFrame frame : dq) {
                if (frame.id > lastEventId) {
                    out.add(frame);
                }
            }
        }
        return out;
    }

    public int bufferedStreams() {
        return streams.size();
    }

    public long totalBufferedFrames() {
        long sum = 0L;
        for (Deque<SseFrame> dq : streams.values()) {
            synchronized (dq) {
                sum += dq.size();
            }
        }
        return sum;
    }
}
