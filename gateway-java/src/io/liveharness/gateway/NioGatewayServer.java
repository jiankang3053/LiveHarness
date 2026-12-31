package io.liveharness.gateway;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.StandardSocketOptions;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.nio.channels.CancelledKeyException;
import java.nio.channels.SelectionKey;
import java.nio.channels.Selector;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Pure JDK 17 non-blocking Selector NIO HTTP/1.1 + SSE Proxy Gateway.
 * Uses java.nio.channels.Selector event loop + async java.net.http.HttpClient.
 */
public final class NioGatewayServer {

    public static final class BufferedResponse {
        public final int status;
        public final String contentType;
        public final byte[] body;
        public final Map<String, String> extraHeaders;

        public BufferedResponse(int status, String contentType, byte[] body, Map<String, String> extraHeaders) {
            this.status = status;
            this.contentType = contentType;
            this.body = body;
            this.extraHeaders = extraHeaders;
        }
    }

    private static final class ConnContext {
        final SocketChannel channel;
        final HttpParser parser = new HttpParser();
        final ConcurrentLinkedQueue<ByteBuffer> writeQueue = new ConcurrentLinkedQueue<>();
        volatile boolean closeAfterWrite = false;
        volatile boolean closed = false;

        ConnContext(SocketChannel channel) {
            this.channel = channel;
        }
    }

    private static final Set<String> RESTRICTED_REQ_HEADERS = Set.of(
            "host", "connection", "content-length", "transfer-encoding", "upgrade", "expect"
    );

    private final String bindHost;
    private final int port;
    private final String upstreamBaseUrl;

    public final TokenBucketLimiter limiter;
    public final CircuitBreaker breaker;
    public final SingleflightRegistry<BufferedResponse> singleflight;
    public final SseEventRingBuffer sseBuffer;
    public final MetricsRegistry metrics;

    private final HttpClient httpClient;
    private final ExecutorService workerPool;
    private final ConcurrentLinkedQueue<Runnable> selectorTasks = new ConcurrentLinkedQueue<>();
    private final ConcurrentHashMap<String, ConcurrentLinkedQueue<SelectionKey>> localSseWaiters = new ConcurrentHashMap<>();
    private final AtomicBoolean running = new AtomicBoolean(false);

    private Selector selector;
    private ServerSocketChannel serverChannel;
    private Thread selectorThread;
    private volatile int actualPort;

    public NioGatewayServer(
            String bindHost,
            int port,
            String upstreamBaseUrl,
            double rateLimitPerSec,
            double burstCapacity,
            int cbFailureThreshold,
            long cbWindowMs,
            long cbOpenDurationMs) {
        this.bindHost = bindHost;
        this.port = port;
        this.upstreamBaseUrl = upstreamBaseUrl.replaceAll("/+$", "");
        this.limiter = new TokenBucketLimiter(rateLimitPerSec, burstCapacity);
        this.breaker = new CircuitBreaker(cbFailureThreshold, cbWindowMs, cbOpenDurationMs);
        this.singleflight = new SingleflightRegistry<>(30_000L, 1024);
        this.sseBuffer = new SseEventRingBuffer(512);
        this.metrics = new MetricsRegistry();
        this.workerPool = Executors.newFixedThreadPool(Math.max(8, Runtime.getRuntime().availableProcessors() * 2));
        this.httpClient = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(Duration.ofSeconds(4))
                .executor(workerPool)
                .build();
    }

    public void start() throws IOException {
        if (!running.compareAndSet(false, true)) {
            return;
        }
        selector = Selector.open();
        serverChannel = ServerSocketChannel.open();
        serverChannel.configureBlocking(false);
        serverChannel.setOption(StandardSocketOptions.SO_REUSEADDR, true);
        serverChannel.bind(new InetSocketAddress(bindHost, port), 512);
        actualPort = ((InetSocketAddress) serverChannel.getLocalAddress()).getPort();
        serverChannel.register(selector, SelectionKey.OP_ACCEPT);

        selectorThread = new Thread(this::runSelectorLoop, "liveharness-nio-selector");
        selectorThread.start();
    }

    public int getPort() {
        return actualPort;
    }

    public void stop() {
        if (!running.compareAndSet(true, false)) {
            return;
        }
        if (selector != null) {
            selector.wakeup();
        }
        if (selectorThread != null) {
            try {
                selectorThread.join(3000);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }
        try {
            if (serverChannel != null) {
                serverChannel.close();
            }
        } catch (IOException ignored) {
        }
        try {
            if (selector != null) {
                selector.close();
            }
        } catch (IOException ignored) {
        }
        workerPool.shutdownNow();
    }

    private void runSelectorLoop() {
        ByteBuffer scratch = ByteBuffer.allocate(32768);
        while (running.get()) {
            try {
                drainSelectorTasks();
                selector.select(25);
                drainSelectorTasks();

                var keys = selector.selectedKeys().iterator();
                while (keys.hasNext()) {
                    SelectionKey key = keys.next();
                    keys.remove();
                    if (!key.isValid()) {
                        continue;
                    }
                    try {
                        if (key.isAcceptable()) {
                            handleAccept(key);
                        } else {
                            if (key.isReadable()) {
                                handleRead(key, scratch);
                            }
                            if (key.isValid() && key.isWritable()) {
                                handleWrite(key);
                            }
                        }
                    } catch (CancelledKeyException ignored) {
                        closeKey(key);
                    } catch (IOException ioEx) {
                        closeKey(key);
                    }
                }
            } catch (Throwable t) {
                if (!running.get()) {
                    break;
                }
            }
        }
    }

    private void drainSelectorTasks() {
        Runnable task;
        while ((task = selectorTasks.poll()) != null) {
            try {
                task.run();
            } catch (Throwable ignored) {
            }
        }
    }

    private void handleAccept(SelectionKey key) throws IOException {
        ServerSocketChannel ssc = (ServerSocketChannel) key.channel();
        SocketChannel client = ssc.accept();
        while (client != null) {
            client.configureBlocking(false);
            client.setOption(StandardSocketOptions.TCP_NODELAY, true);
            ConnContext ctx = new ConnContext(client);
            client.register(selector, SelectionKey.OP_READ, ctx);
            metrics.activeConnections.incrementAndGet();
            client = ssc.accept();
        }
    }

    private void handleRead(SelectionKey key, ByteBuffer scratch) throws IOException {
        ConnContext ctx = (ConnContext) key.attachment();
        if (ctx == null || ctx.closed) {
            closeKey(key);
            return;
        }
        scratch.clear();
        int n = ctx.channel.read(scratch);
        if (n < 0) {
            closeKey(key);
            return;
        }
        if (n == 0) {
            return;
        }
        scratch.flip();
        ctx.parser.append(scratch);

        while (true) {
            HttpParser.HttpRequest req;
            try {
                req = ctx.parser.pollRequest();
            } catch (IllegalArgumentException badReq) {
                sendBuffered(key, ctx, new BufferedResponse(
                        400, "application/json", ("{\"error\":\"" + badReq.getMessage() + "\"}").getBytes(StandardCharsets.UTF_8), Map.of()), true);
                return;
            }
            if (req == null) {
                break;
            }
            dispatchRequest(key, ctx, req);
        }
    }

    private void handleWrite(SelectionKey key) throws IOException {
        ConnContext ctx = (ConnContext) key.attachment();
        if (ctx == null || ctx.closed) {
            closeKey(key);
            return;
        }
        while (true) {
            ByteBuffer head = ctx.writeQueue.peek();
            if (head == null) {
                // Queue empty
                int ops = key.interestOps();
                if ((ops & SelectionKey.OP_WRITE) != 0) {
                    key.interestOps(ops & ~SelectionKey.OP_WRITE);
                }
                if (ctx.closeAfterWrite) {
                    closeKey(key);
                }
                break;
            }
            ctx.channel.write(head);
            if (head.hasRemaining()) {
                // Socket send buffer full; wait for next OP_WRITE
                break;
            }
            ctx.writeQueue.poll();
        }
    }

    private void enqueueRawWrite(SelectionKey key, ByteBuffer buf, boolean closeWhenDone) {
        ConnContext ctx = (ConnContext) key.attachment();
        if (ctx == null || ctx.closed) {
            return;
        }
        if (closeWhenDone) {
            ctx.closeAfterWrite = true;
        }
        // Fast-path flush when already executing on the Selector event-loop thread
        if (Thread.currentThread() == selectorThread && ctx.writeQueue.isEmpty() && key.isValid()) {
            try {
                if (buf.hasRemaining()) {
                    ctx.channel.write(buf);
                }
                if (!buf.hasRemaining()) {
                    if (ctx.closeAfterWrite) {
                        closeKey(key);
                    }
                    return;
                }
            } catch (IOException ioEx) {
                closeKey(key);
                return;
            }
        }
        ctx.writeQueue.add(buf);
        selectorTasks.add(() -> {
            if (!key.isValid() || ctx.closed) {
                return;
            }
            int ops = key.interestOps();
            if ((ops & SelectionKey.OP_WRITE) == 0) {
                key.interestOps(ops | SelectionKey.OP_WRITE);
            }
        });
        if (selector != null && Thread.currentThread() != selectorThread) {
            selector.wakeup();
        }
    }

    private void closeKey(SelectionKey key) {
        ConnContext ctx = (ConnContext) key.attachment();
        if (ctx != null && !ctx.closed) {
            ctx.closed = true;
            metrics.activeConnections.decrementAndGet();
            try {
                ctx.channel.close();
            } catch (IOException ignored) {
            }
        }
        key.cancel();
    }

    private void dispatchRequest(SelectionKey key, ConnContext ctx, HttpParser.HttpRequest req) {
        long startNanos = System.nanoTime();
        metrics.requestsTotal.incrementAndGet();
        boolean closeConn = req.wantsClose();

        // 1. Local gateway endpoints (never rate-limited or circuit-broken)
        if ("GET".equals(req.method) && "/health".equals(req.path)) {
            byte[] b = "{\"status\":\"ok\",\"engine\":\"JDK17_NIO_SELECTOR\"}".getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(key, ctx, new BufferedResponse(200, "application/json", b, Map.of()), closeConn, startNanos);
            return;
        }
        if ("GET".equals(req.method) && "/gateway/status".equals(req.path)) {
            byte[] b = metrics.toStatusJson(breaker, limiter, singleflight, sseBuffer).getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(key, ctx, new BufferedResponse(200, "application/json", b, Map.of()), closeConn, startNanos);
            return;
        }
        if ("GET".equals(req.method) && "/metrics".equals(req.path)) {
            byte[] b = metrics.toPrometheusText(breaker).getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(key, ctx, new BufferedResponse(200, "text/plain; version=0.0.4", b, Map.of()), closeConn, startNanos);
            return;
        }
        if ("POST".equals(req.method) && "/gateway/circuit-breaker/reset".equals(req.path)) {
            breaker.reset();
            limiter.reset();
            byte[] b = "{\"reset\":true,\"circuit_breaker_state\":\"CLOSED\"}".getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(key, ctx, new BufferedResponse(200, "application/json", b, Map.of()), closeConn, startNanos);
            return;
        }
        if (req.path.startsWith("/gateway/sse-publish/")) {
            String streamId = req.path.substring("/gateway/sse-publish/".length());
            String bodyStr = new String(req.body, StandardCharsets.UTF_8);
            long seq = extractSseIdFromQueryOrBody(req.query, bodyStr);
            String frameText = "id: " + seq + "\nevent: message\ndata: " + bodyStr + "\n\n";
            sseBuffer.recordFrame(streamId, seq, "message", frameText);
            pushFrameToLocalWaiters(streamId, frameText);
            byte[] b = ("{\"published\":true,\"stream_id\":\"" + streamId + "\",\"id\":" + seq + "}").getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(key, ctx, new BufferedResponse(200, "application/json", b, Map.of()), closeConn, startNanos);
            return;
        }
        if (req.path.startsWith("/gateway/sse-stream/")) {
            String streamId = req.path.substring("/gateway/sse-stream/".length());
            handleLocalSseStream(key, ctx, req, streamId, startNanos);
            return;
        }

        // 2. Multi-tenant Token Bucket Limiter
        String tenantId = req.header("x-tenant-id");
        TokenBucketLimiter.AcquireResult acq = limiter.tryAcquire(tenantId);
        if (!acq.allowed) {
            metrics.rateLimitedTotal.incrementAndGet();
            byte[] body = ("{\"error\":\"Too Many Requests\",\"retry_after_ms\":" + acq.retryAfterMs + "}").getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(
                    key,
                    ctx,
                    new BufferedResponse(
                            429,
                            "application/json",
                            body,
                            Map.of("Retry-After", String.valueOf(Math.max(1L, acq.retryAfterMs / 1000L)))
                    ),
                    closeConn,
                    startNanos);
            return;
        }

        // 3. SSE Proxy path (/api/runs/{id}/events or Accept: text/event-stream)
        String accept = req.header("accept");
        boolean isSse = (accept != null && accept.contains("text/event-stream"))
                || (req.path.startsWith("/api/runs/") && req.path.endsWith("/events"));
        if (isSse) {
            handleProxySse(key, ctx, req, startNanos);
            return;
        }

        // 4. Standard Proxy with Singleflight + Circuit Breaker
        String idemKey = req.header("idempotency-key");
        if (idemKey == null || idemKey.isBlank()) {
            idemKey = req.header("x-idempotency-key");
        }

        if (idemKey != null && !idemKey.isBlank()) {
            String tenantKey = (tenantId == null || tenantId.isBlank()) ? "default" : tenantId.trim();
            String sfKey = tenantKey + ":" + req.method + ":" + req.rawTarget + ":" + idemKey.trim();
            singleflight
                    .execute(
                            sfKey,
                            () -> executeUpstreamBuffered(req),
                            resp -> resp.status < 500)
                    .whenComplete((sfRes, err) -> {
                        if (err != null) {
                            byte[] b = ("{\"error\":\"Upstream error: " + escapeJson(err.getMessage()) + "\"}").getBytes(StandardCharsets.UTF_8);
                            sendBufferedWithLatency(key, ctx, new BufferedResponse(502, "application/json", b, Map.of()), closeConn, startNanos);
                            return;
                        }
                        if (sfRes.coalesced) {
                            metrics.singleflightCoalescedTotal.incrementAndGet();
                        }
                        if (sfRes.cacheHit) {
                            metrics.idempotencyCacheHitsTotal.incrementAndGet();
                        }
                        sendBufferedWithLatency(key, ctx, sfRes.value, closeConn, startNanos);
                    });
            return;
        }

        executeUpstreamBuffered(req).whenComplete((resp, err) -> {
            if (err != null) {
                byte[] b = ("{\"error\":\"Upstream error: " + escapeJson(err.getMessage()) + "\"}").getBytes(StandardCharsets.UTF_8);
                sendBufferedWithLatency(key, ctx, new BufferedResponse(502, "application/json", b, Map.of()), closeConn, startNanos);
                return;
            }
            sendBufferedWithLatency(key, ctx, resp, closeConn, startNanos);
        });
    }

    private CompletableFuture<BufferedResponse> executeUpstreamBuffered(HttpParser.HttpRequest req) {
        if (!breaker.allowRequest()) {
            metrics.circuitRejectedTotal.incrementAndGet();
            byte[] b = "{\"error\":\"Circuit Breaker OPEN\",\"state\":\"OPEN\"}".getBytes(StandardCharsets.UTF_8);
            return CompletableFuture.completedFuture(new BufferedResponse(503, "application/json", b, Map.of()));
        }

        URI uri = URI.create(upstreamBaseUrl + req.rawTarget);
        HttpRequest.Builder builder = HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(15));
        for (Map.Entry<String, String> entry : req.headers.entrySet()) {
            if (!RESTRICTED_REQ_HEADERS.contains(entry.getKey())) {
                builder.header(entry.getKey(), entry.getValue());
            }
        }
        HttpRequest.BodyPublisher pub = (req.body.length > 0)
                ? HttpRequest.BodyPublishers.ofByteArray(req.body)
                : HttpRequest.BodyPublishers.noBody();
        builder.method(req.method, pub);

        return httpClient.sendAsync(builder.build(), HttpResponse.BodyHandlers.ofByteArray())
                .handle((resp, err) -> {
                    if (err != null) {
                        metrics.upstreamErrorsTotal.incrementAndGet();
                        breaker.recordFailure();
                        byte[] b = ("{\"error\":\"Upstream failure: " + escapeJson(err.getMessage()) + "\"}").getBytes(StandardCharsets.UTF_8);
                        return new BufferedResponse(502, "application/json", b, Map.of());
                    }
                    int status = resp.statusCode();
                    if (status >= 500) {
                        metrics.upstreamErrorsTotal.incrementAndGet();
                        breaker.recordFailure();
                    } else {
                        breaker.recordSuccess();
                    }
                    String ct = resp.headers().firstValue("content-type").orElse("application/json");
                    return new BufferedResponse(status, ct, resp.body(), Map.of());
                });
    }

    private void handleLocalSseStream(
            SelectionKey key,
            ConnContext ctx,
            HttpParser.HttpRequest req,
            String streamId,
            long startNanos) {
        long lastId = parseLastEventId(req);
        String hdr = "HTTP/1.1 200 OK\r\n"
                + "Content-Type: text/event-stream; charset=utf-8\r\n"
                + "Cache-Control: no-cache\r\n"
                + "Connection: close\r\n\r\n";
        enqueueRawWrite(key, ByteBuffer.wrap(hdr.getBytes(StandardCharsets.UTF_8)), false);

        List<SseEventRingBuffer.SseFrame> replay = sseBuffer.replayAfter(streamId, lastId);
        if (!replay.isEmpty()) {
            metrics.sseReplaysTotal.incrementAndGet();
            metrics.sseReplayedFramesTotal.addAndGet(replay.size());
            StringBuilder sb = new StringBuilder();
            for (SseEventRingBuffer.SseFrame f : replay) {
                sb.append(f.rawText);
            }
            enqueueRawWrite(key, ByteBuffer.wrap(sb.toString().getBytes(StandardCharsets.UTF_8)), false);
        }

        boolean closeAfter = req.query.contains("close_after_replay=true");
        if (closeAfter) {
            enqueueRawWrite(key, ByteBuffer.wrap("event: stream_end\ndata: {\"replayed\":true}\n\n".getBytes(StandardCharsets.UTF_8)), true);
            metrics.recordLatencyNanos(System.nanoTime() - startNanos);
            return;
        }
        localSseWaiters.computeIfAbsent(streamId, k -> new ConcurrentLinkedQueue<>()).add(key);
        metrics.recordLatencyNanos(System.nanoTime() - startNanos);
    }

    private void pushFrameToLocalWaiters(String streamId, String frameText) {
        ConcurrentLinkedQueue<SelectionKey> q = localSseWaiters.get(streamId);
        if (q == null) {
            return;
        }
        byte[] bytes = frameText.getBytes(StandardCharsets.UTF_8);
        for (SelectionKey k : q) {
            if (!k.isValid()) {
                q.remove(k);
                continue;
            }
            enqueueRawWrite(k, ByteBuffer.wrap(bytes), false);
        }
    }

    private void handleProxySse(
            SelectionKey key,
            ConnContext ctx,
            HttpParser.HttpRequest req,
            long startNanos) {
        if (!breaker.allowRequest()) {
            metrics.circuitRejectedTotal.incrementAndGet();
            byte[] b = "{\"error\":\"Circuit Breaker OPEN\"}".getBytes(StandardCharsets.UTF_8);
            sendBufferedWithLatency(key, ctx, new BufferedResponse(503, "application/json", b, Map.of()), true, startNanos);
            return;
        }

        final String streamId = req.path;
        final long lastId = parseLastEventId(req);
        final boolean isGetStream = "GET".equals(req.method);

        List<SseEventRingBuffer.SseFrame> replayCandidate = List.of();
        long highestSent = lastId;
        if (isGetStream && lastId >= 0) {
            List<SseEventRingBuffer.SseFrame> rawReplay = sseBuffer.replayAfter(streamId, lastId);
            // Only replay a strictly contiguous prefix starting at lastId + 1 (never skip missing frames)
            if (!rawReplay.isEmpty() && rawReplay.get(0).id == lastId + 1) {
                List<SseEventRingBuffer.SseFrame> contiguous = new ArrayList<>(rawReplay.size());
                long expectedId = lastId + 1;
                for (SseEventRingBuffer.SseFrame f : rawReplay) {
                    if (f.id != expectedId) {
                        break;
                    }
                    contiguous.add(f);
                    highestSent = f.id;
                    expectedId++;
                }
                replayCandidate = contiguous;
            }
        }
        final List<SseEventRingBuffer.SseFrame> contiguousReplay = replayCandidate;
        final long cursorFloor = highestSent;

        workerPool.submit(() -> {
            try {
                URI uri = URI.create(upstreamBaseUrl + req.rawTarget);
                HttpRequest.Builder builder = HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(120));
                for (Map.Entry<String, String> entry : req.headers.entrySet()) {
                    String hname = entry.getKey();
                    if (!RESTRICTED_REQ_HEADERS.contains(hname) && !"last-event-id".equals(hname)) {
                        builder.header(hname, entry.getValue());
                    }
                }
                if (isGetStream && cursorFloor > 0) {
                    builder.header("Last-Event-ID", String.valueOf(cursorFloor));
                }
                HttpRequest.BodyPublisher pub = (req.body.length > 0)
                        ? HttpRequest.BodyPublishers.ofByteArray(req.body)
                        : HttpRequest.BodyPublishers.noBody();
                builder.method(req.method, pub);

                HttpResponse<InputStream> resp = httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofInputStream());
                int status = resp.statusCode();
                if (status >= 400) {
                    if (status >= 500) {
                        breaker.recordFailure();
                        metrics.upstreamErrorsTotal.incrementAndGet();
                    } else {
                        breaker.recordSuccess();
                    }
                    byte[] errBody;
                    try (InputStream errIs = resp.body()) {
                        errBody = errIs.readNBytes(65536);
                    }
                    String ct = resp.headers().firstValue("content-type").orElse("application/json");
                    sendBuffered(key, ctx, new BufferedResponse(status, ct, errBody, Map.of()), true);
                    return;
                }

                breaker.recordSuccess();
                String sseHeader = "HTTP/1.1 200 OK\r\n"
                        + "Content-Type: text/event-stream; charset=utf-8\r\n"
                        + "Cache-Control: no-cache\r\n"
                        + "Connection: close\r\n"
                        + "X-Gateway-Engine: JDK17-NIO-Selector\r\n\r\n";
                enqueueRawWrite(key, ByteBuffer.wrap(sseHeader.getBytes(StandardCharsets.UTF_8)), false);

                if (!contiguousReplay.isEmpty()) {
                    metrics.sseReplaysTotal.incrementAndGet();
                    metrics.sseReplayedFramesTotal.addAndGet(contiguousReplay.size());
                    StringBuilder sb = new StringBuilder();
                    for (SseEventRingBuffer.SseFrame f : contiguousReplay) {
                        sb.append(f.rawText);
                    }
                    enqueueRawWrite(key, ByteBuffer.wrap(sb.toString().getBytes(StandardCharsets.UTF_8)), false);
                }

                try (InputStream is = resp.body()) {
                    byte[] buf = new byte[4096];
                    ByteArrayOutputStream frameAccum = new ByteArrayOutputStream();
                    int read;
                    while ((read = is.read(buf)) != -1) {
                        if (ctx.closed || !key.isValid()) {
                            break;
                        }
                        frameAccum.write(buf, 0, read);
                        byte[] data = frameAccum.toByteArray();
                        int pos = 0;
                        while (pos < data.length) {
                            int boundaryEnd = findSseBoundaryEnd(data, pos);
                            if (boundaryEnd < 0) {
                                break;
                            }
                            byte[] frameBytes = java.util.Arrays.copyOfRange(data, pos, boundaryEnd);
                            pos = boundaryEnd;
                            String rawFrame = new String(frameBytes, StandardCharsets.UTF_8);
                            long frameId = parseFrameId(rawFrame);
                            String evName = parseFrameEvent(rawFrame);
                            if (isGetStream && frameId > 0) {
                                sseBuffer.recordFrame(streamId, frameId, evName, rawFrame);
                            }
                            if (frameId <= 0 || frameId > cursorFloor) {
                                enqueueRawWrite(key, ByteBuffer.wrap(frameBytes), false);
                            }
                        }
                        frameAccum.reset();
                        if (pos < data.length) {
                            frameAccum.write(data, pos, data.length - pos);
                        }
                    }
                    if (frameAccum.size() > 0 && !ctx.closed && key.isValid()) {
                        enqueueRawWrite(key, ByteBuffer.wrap(frameAccum.toByteArray()), false);
                    }
                }
                enqueueRawWrite(key, ByteBuffer.allocate(0), true);
            } catch (Exception ex) {
                breaker.recordFailure();
                metrics.upstreamErrorsTotal.incrementAndGet();
                byte[] b = ("{\"error\":\"Upstream SSE error: " + escapeJson(ex.getMessage()) + "\"}").getBytes(StandardCharsets.UTF_8);
                sendBuffered(key, ctx, new BufferedResponse(502, "application/json", b, Map.of()), true);
            } finally {
                metrics.recordLatencyNanos(System.nanoTime() - startNanos);
            }
        });
    }

    private static int findSseBoundaryEnd(byte[] data, int from) {
        for (int i = from; i < data.length; i++) {
            if (i + 1 < data.length && data[i] == '\n' && data[i + 1] == '\n') {
                return i + 2;
            }
            if (i + 3 < data.length
                    && data[i] == '\r'
                    && data[i + 1] == '\n'
                    && data[i + 2] == '\r'
                    && data[i + 3] == '\n') {
                return i + 4;
            }
        }
        return -1;
    }

    private void sendBufferedWithLatency(
            SelectionKey key,
            ConnContext ctx,
            BufferedResponse resp,
            boolean closeConn,
            long startNanos) {
        sendBuffered(key, ctx, resp, closeConn);
        metrics.recordLatencyNanos(System.nanoTime() - startNanos);
    }

    private void sendBuffered(
            SelectionKey key,
            ConnContext ctx,
            BufferedResponse resp,
            boolean closeConn) {
        StringBuilder sb = new StringBuilder();
        sb.append("HTTP/1.1 ").append(resp.status).append(' ').append(reasonPhrase(resp.status)).append("\r\n");
        sb.append("Content-Type: ").append(resp.contentType).append("\r\n");
        sb.append("Content-Length: ").append(resp.body.length).append("\r\n");
        sb.append("Connection: ").append(closeConn ? "close" : "keep-alive").append("\r\n");
        sb.append("X-Gateway-Engine: JDK17-NIO-Selector\r\n");
        for (Map.Entry<String, String> h : resp.extraHeaders.entrySet()) {
            sb.append(h.getKey()).append(": ").append(h.getValue()).append("\r\n");
        }
        sb.append("\r\n");
        byte[] headBytes = sb.toString().getBytes(StandardCharsets.ISO_8859_1);
        ByteBuffer combined = ByteBuffer.allocate(headBytes.length + resp.body.length);
        combined.put(headBytes);
        combined.put(resp.body);
        combined.flip();
        enqueueRawWrite(key, combined, closeConn);
    }

    private static long parseLastEventId(HttpParser.HttpRequest req) {
        String h = req.header("last-event-id");
        if (h != null && !h.isBlank()) {
            try {
                return Long.parseLong(h.trim());
            } catch (NumberFormatException ignored) {
            }
        }
        if (req.query.contains("last_event_id=")) {
            for (String pair : req.query.split("&")) {
                if (pair.startsWith("last_event_id=")) {
                    try {
                        return Long.parseLong(pair.substring("last_event_id=".length()));
                    } catch (NumberFormatException ignored) {
                    }
                }
            }
        }
        return -1L;
    }

    private static long extractSseIdFromQueryOrBody(String query, String body) {
        if (query != null && query.contains("id=")) {
            for (String p : query.split("&")) {
                if (p.startsWith("id=")) {
                    try {
                        return Long.parseLong(p.substring(3));
                    } catch (NumberFormatException ignored) {
                    }
                }
            }
        }
        return Math.abs(System.nanoTime());
    }

    private static long parseFrameId(String frame) {
        for (String line : frame.split("\n")) {
            if (line.startsWith("id:")) {
                try {
                    return Long.parseLong(line.substring(3).trim());
                } catch (NumberFormatException ignored) {
                    return -1L;
                }
            }
        }
        return -1L;
    }

    private static String parseFrameEvent(String frame) {
        for (String line : frame.split("\n")) {
            if (line.startsWith("event:")) {
                return line.substring(6).trim();
            }
        }
        return "message";
    }

    private static String reasonPhrase(int status) {
        return switch (status) {
            case 200 -> "OK";
            case 400 -> "Bad Request";
            case 401 -> "Unauthorized";
            case 403 -> "Forbidden";
            case 404 -> "Not Found";
            case 405 -> "Method Not Allowed";
            case 422 -> "Unprocessable Entity";
            case 429 -> "Too Many Requests";
            case 500 -> "Internal Server Error";
            case 502 -> "Bad Gateway";
            case 503 -> "Service Unavailable";
            default -> "Status";
        };
    }

    private static String escapeJson(String s) {
        if (s == null) {
            return "";
        }
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", " ");
    }
}
