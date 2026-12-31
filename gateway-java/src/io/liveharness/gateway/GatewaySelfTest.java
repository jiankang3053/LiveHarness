package io.liveharness.gateway;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.nio.channels.SelectionKey;
import java.nio.channels.Selector;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.nio.charset.StandardCharsets;
import java.net.InetSocketAddress;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Zero-dependency pure JDK 17 self-test suite verifying TokenBucket, Singleflight,
 * CircuitBreaker, SSE RingBuffer replay, and real localhost NioGatewayServer proxy I/O.
 */
public final class GatewaySelfTest {

    private static void check(boolean cond, String msg) {
        if (!cond) {
            throw new AssertionError("FAILED: " + msg);
        }
    }

    private static void testTokenBucket() {
        TokenBucketLimiter limiter = new TokenBucketLimiter(10.0, 3.0);
        check(limiter.tryAcquire("tenant-a").allowed, "tenant-a #1 allowed");
        check(limiter.tryAcquire("tenant-a").allowed, "tenant-a #2 allowed");
        check(limiter.tryAcquire("tenant-a").allowed, "tenant-a #3 allowed");
        check(!limiter.tryAcquire("tenant-a").allowed, "tenant-a #4 throttled");
        // Isolated tenant-b unaffected
        check(limiter.tryAcquire("tenant-b").allowed, "tenant-b #1 allowed independently");
        System.out.println("[PASS] TokenBucketLimiter multi-tenant isolation & burst cap");
    }

    private static void testCircuitBreaker() throws Exception {
        CircuitBreaker cb = new CircuitBreaker(3, 5000, 120);
        check(cb.getState() == CircuitBreaker.State.CLOSED, "starts CLOSED");
        cb.recordFailure();
        cb.recordFailure();
        check(cb.getState() == CircuitBreaker.State.CLOSED, "still CLOSED after 2 failures");
        cb.recordFailure();
        check(cb.getState() == CircuitBreaker.State.OPEN, "trips OPEN on 3rd failure");
        check(!cb.allowRequest(), "rejects while OPEN");
        Thread.sleep(160);
        check(cb.allowRequest(), "allows HALF_OPEN probe after openDurationMs");
        check(cb.getState() == CircuitBreaker.State.HALF_OPEN, "state is HALF_OPEN");
        cb.recordSuccess();
        check(cb.getState() == CircuitBreaker.State.CLOSED, "probe success restores CLOSED");
        System.out.println("[PASS] CircuitBreaker CLOSED -> OPEN -> HALF_OPEN -> CLOSED");
    }

    private static void testSingleflightCoalescing() throws Exception {
        SingleflightRegistry<String> sf = new SingleflightRegistry<>(5000, 64);
        AtomicInteger upstreamCalls = new AtomicInteger(0);
        CountDownLatch gate = new CountDownLatch(1);

        List<CompletableFuture<SingleflightRegistry.ExecutionResult<String>>> futures = new ArrayList<>();
        for (int i = 0; i < 16; i++) {
            futures.add(sf.execute(
                    "POST:/v1/run:idem-xyz",
                    () -> CompletableFuture.supplyAsync(() -> {
                        upstreamCalls.incrementAndGet();
                        try {
                            gate.await();
                        } catch (InterruptedException ignored) {
                        }
                        return "ok-result";
                    }),
                    val -> true));
        }
        Thread.sleep(40);
        gate.countDown();
        int coalesced = 0;
        for (var f : futures) {
            var res = f.get();
            check("ok-result".equals(res.value), "all waiters receive identical result");
            if (res.coalesced) {
                coalesced++;
            }
        }
        check(upstreamCalls.get() == 1, "expected exactly 1 upstream call, got " + upstreamCalls.get());
        check(coalesced == 15, "expected 15 coalesced followers, got " + coalesced);

        // Subsequent call hits TTL cache without invoking upstream
        var cached = sf.execute("POST:/v1/run:idem-xyz", () -> {
            upstreamCalls.incrementAndGet();
            return CompletableFuture.completedFuture("unexpected");
        }, val -> true).get();
        check(cached.cacheHit && upstreamCalls.get() == 1, "TTL cache hit without upstream call");
        System.out.println("[PASS] SingleflightRegistry coalescing (16 -> 1) + TTL idempotency cache");
    }

    private static void testSseRingBuffer() {
        SseEventRingBuffer rb = new SseEventRingBuffer(5);
        for (long i = 1; i <= 7; i++) {
            rb.recordFrame("run-1", i, "step", "id: " + i + "\ndata: {\"s\":" + i + "}\n\n");
        }
        var replay = rb.replayAfter("run-1", 4);
        check(replay.size() == 3, "expected 3 frames after id=4, got " + replay.size());
        check(replay.get(0).id == 5 && replay.get(2).id == 7, "ordered replay IDs 5..7");
        System.out.println("[PASS] SseEventRingBuffer bounded window & Last-Event-ID replay");
    }

    private static void testLiveNioProxyAndSseReconnect() throws Exception {
        // Spin up a tiny raw NIO dummy upstream server on ephemeral port (no com.sun.net.httpserver!)
        AtomicInteger upstreamHits = new AtomicInteger(0);
        AtomicInteger failMode = new AtomicInteger(0); // 0 = 200 OK, 1 = 503
        ServerSocketChannel upstreamSsc = ServerSocketChannel.open();
        upstreamSsc.bind(new InetSocketAddress("127.0.0.1", 0));
        int upstreamPort = ((InetSocketAddress) upstreamSsc.getLocalAddress()).getPort();
        Thread upstreamThread = new Thread(() -> {
            try {
                while (!Thread.currentThread().isInterrupted()) {
                    SocketChannel sc = upstreamSsc.accept();
                    upstreamHits.incrementAndGet();
                    HttpParser upParser = new HttpParser();
                    ByteBuffer buf = ByteBuffer.allocate(4096);
                    HttpParser.HttpRequest parsedReq = null;
                    while (parsedReq == null) {
                        buf.clear();
                        int n = sc.read(buf);
                        if (n < 0) {
                            break;
                        }
                        if (n > 0) {
                            buf.flip();
                            upParser.append(buf);
                            parsedReq = upParser.pollRequest();
                        }
                    }
                    if (parsedReq == null) {
                        sc.close();
                        continue;
                    }
                    String reqBody = new String(parsedReq.body, StandardCharsets.UTF_8);
                    if ("POST".equals(parsedReq.method) && "/v1/chat/completions".equals(parsedReq.path)) {
                        String auth = parsedReq.header("authorization");
                        if (!"Bearer test-secret".equals(auth) || !reqBody.contains("\"stream\":true")) {
                            String err = "{\"err\":\"missing auth or body\"}";
                            String resp = "HTTP/1.1 400 Bad Request\r\nContent-Type: application/json\r\nContent-Length: "
                                    + err.length() + "\r\nConnection: close\r\n\r\n" + err;
                            sc.write(ByteBuffer.wrap(resp.getBytes(StandardCharsets.UTF_8)));
                            sc.close();
                            continue;
                        }
                        String sseBody = "data: {\"choices\":[{\"delta\":{\"content\":\"你好SSE\"}}]}\n\ndata: [DONE]\n\n";
                        byte[] sseBytes = sseBody.getBytes(StandardCharsets.UTF_8);
                        String resp = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\n"
                                + "Content-Length: " + sseBytes.length + "\r\nConnection: close\r\n\r\n";
                        sc.write(ByteBuffer.wrap(resp.getBytes(StandardCharsets.ISO_8859_1)));
                        sc.write(ByteBuffer.wrap(sseBytes));
                        sc.close();
                        continue;
                    }
                    if ("GET".equals(parsedReq.method) && "/api/runs/missing/events".equals(parsedReq.path)) {
                        String nf = "{\"detail\":\"Not Found\"}";
                        String resp = "HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\nContent-Length: "
                                + nf.length() + "\r\nConnection: close\r\n\r\n" + nf;
                        sc.write(ByteBuffer.wrap(resp.getBytes(StandardCharsets.UTF_8)));
                        sc.close();
                        continue;
                    }
                    int code = failMode.get() == 1 ? 503 : 200;
                    String body = code == 503 ? "{\"err\":\"down\"}" : "{\"upstream_ok\":true,\"hit\":" + upstreamHits.get() + "}";
                    String resp = "HTTP/1.1 " + code + " OK\r\nContent-Type: application/json\r\n"
                            + "Content-Length: " + body.length() + "\r\nConnection: close\r\n\r\n" + body;
                    sc.write(ByteBuffer.wrap(resp.getBytes(StandardCharsets.UTF_8)));
                    sc.close();
                }
            } catch (Exception ignored) {
            }
        });
        upstreamThread.setDaemon(true);
        upstreamThread.start();

        NioGatewayServer gw = new NioGatewayServer(
                "127.0.0.1", 0, "http://127.0.0.1:" + upstreamPort,
                1000.0, 1000.0, 3, 5000, 150);
        gw.start();
        try {
            HttpClient client = HttpClient.newHttpClient();
            String base = "http://127.0.0.1:" + gw.getPort();

            // 1. Health & status
            var h = client.send(HttpRequest.newBuilder(URI.create(base + "/health")).GET().build(), HttpResponse.BodyHandlers.ofString());
            check(h.statusCode() == 200 && h.body().contains("JDK17_NIO_SELECTOR"), "gateway /health");

            // 2. Concurrent singleflight proxy requests
            List<CompletableFuture<HttpResponse<String>>> cfList = new ArrayList<>();
            for (int i = 0; i < 10; i++) {
                var req = HttpRequest.newBuilder(URI.create(base + "/api/test-sf"))
                        .header("Idempotency-Key", "sf-key-99")
                        .header("X-Tenant-Id", "t1")
                        .GET().build();
                cfList.add(client.sendAsync(req, HttpResponse.BodyHandlers.ofString()));
            }
            for (var cf : cfList) {
                var r = cf.get();
                check(r.statusCode() == 200 && r.body().contains("upstream_ok"), "proxied singleflight response");
            }
            check(upstreamHits.get() == 1, "10 concurrent requests hit upstream 1 time, got " + upstreamHits.get());

            // 2b. Cross-tenant Idempotency-Key must NOT collide
            var t2Resp = client.send(
                    HttpRequest.newBuilder(URI.create(base + "/api/test-sf"))
                            .header("Idempotency-Key", "sf-key-99")
                            .header("X-Tenant-Id", "t2")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString());
            check(t2Resp.statusCode() == 200 && t2Resp.body().contains("\"hit\":2"),
                    "tenant t2 must not receive t1 cached response, got: " + t2Resp.body());

            // 2c. POST SSE proxy preserves method, body, auth header, and UTF-8 bytes + propagates 404
            var postSseResp = client.send(
                    HttpRequest.newBuilder(URI.create(base + "/v1/chat/completions"))
                            .header("Accept", "text/event-stream")
                            .header("Content-Type", "application/json")
                            .header("Authorization", "Bearer test-secret")
                            .POST(HttpRequest.BodyPublishers.ofString("{\"model\":\"test\",\"stream\":true}"))
                            .build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            check(postSseResp.statusCode() == 200 && postSseResp.body().contains("你好SSE"),
                    "POST SSE proxy failed: " + postSseResp.statusCode() + " " + postSseResp.body());

            var sse404 = client.send(
                    HttpRequest.newBuilder(URI.create(base + "/api/runs/missing/events"))
                            .header("Accept", "text/event-stream")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString());
            check(sse404.statusCode() == 404, "SSE 404 must propagate 404, got " + sse404.statusCode());

            // 3. SSE publish + Last-Event-ID replay over real NIO TCP socket
            for (int seq = 1; seq <= 5; seq++) {
                var pub = HttpRequest.newBuilder(URI.create(base + "/gateway/sse-publish/streamA?id=" + seq))
                        .POST(HttpRequest.BodyPublishers.ofString("{\"seq\":" + seq + "}"))
                        .build();
                check(client.send(pub, HttpResponse.BodyHandlers.ofString()).statusCode() == 200, "sse publish " + seq);
            }
            var sseResp = client.send(
                    HttpRequest.newBuilder(URI.create(base + "/gateway/sse-stream/streamA?close_after_replay=true"))
                            .header("Last-Event-ID", "2")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString());
            check(sseResp.statusCode() == 200, "sse replay status 200");
            check(!sseResp.body().contains("id: 2\n") && sseResp.body().contains("id: 3\n") && sseResp.body().contains("id: 5\n"),
                    "SSE Last-Event-ID=2 replayed frames 3..5");

            // 4. Circuit breaker trip & reset
            failMode.set(1);
            for (int i = 0; i < 3; i++) {
                var r = client.send(HttpRequest.newBuilder(URI.create(base + "/api/fail-" + i)).GET().build(), HttpResponse.BodyHandlers.ofString());
                check(r.statusCode() == 503, "upstream 503 propagated");
            }
            check(gw.breaker.getState() == CircuitBreaker.State.OPEN, "breaker OPEN after 3 upstream 503s");
            var rejected = client.send(HttpRequest.newBuilder(URI.create(base + "/api/blocked")).GET().build(), HttpResponse.BodyHandlers.ofString());
            check(rejected.statusCode() == 503 && rejected.body().contains("Circuit Breaker OPEN"), "fail-fast 503 when OPEN");

            var metricsResp = client.send(HttpRequest.newBuilder(URI.create(base + "/metrics")).GET().build(), HttpResponse.BodyHandlers.ofString());
            check(metricsResp.statusCode() == 200 && metricsResp.body().contains("liveharness_gateway_requests_total"), "Prometheus /metrics");

            System.out.println("[PASS] Live NioGatewayServer proxy, singleflight, SSE Last-Event-ID, CB & /metrics");
        } finally {
            gw.stop();
            upstreamThread.interrupt();
            upstreamSsc.close();
        }
    }

    private static void testProxySseRingBufferGapDelegation() throws Exception {
        List<String> upstreamSeenLastEventIds = java.util.Collections.synchronizedList(new ArrayList<>());
        ServerSocketChannel upstreamSsc = ServerSocketChannel.open();
        upstreamSsc.bind(new InetSocketAddress("127.0.0.1", 0));
        int upstreamPort = ((InetSocketAddress) upstreamSsc.getLocalAddress()).getPort();

        Thread upstreamThread = new Thread(() -> {
            try {
                while (!Thread.currentThread().isInterrupted()) {
                    SocketChannel sc = upstreamSsc.accept();
                    HttpParser upParser = new HttpParser();
                    ByteBuffer buf = ByteBuffer.allocate(4096);
                    HttpParser.HttpRequest parsedReq = null;
                    while (parsedReq == null) {
                        buf.clear();
                        int n = sc.read(buf);
                        if (n < 0) {
                            break;
                        }
                        if (n > 0) {
                            buf.flip();
                            upParser.append(buf);
                            parsedReq = upParser.pollRequest();
                        }
                    }
                    if (parsedReq == null) {
                        sc.close();
                        continue;
                    }
                    String lastIdHeader = parsedReq.header("last-event-id");
                    upstreamSeenLastEventIds.add(lastIdHeader == null ? "<none>" : lastIdHeader);

                    int fromId = 1;
                    int toId = 520; // Exceeds NioGatewayServer's 512-frame SseEventRingBuffer capacity -> evicts 1..8
                    if ("3".equals(lastIdHeader)) {
                        fromId = 4;
                        toId = 521;
                    } else if ("523".equals(lastIdHeader)) {
                        fromId = 524;
                        toId = 526;
                    } else if (lastIdHeader != null) {
                        int parsed = Integer.parseInt(lastIdHeader);
                        fromId = parsed + 1;
                        toId = parsed + 1;
                    }

                    StringBuilder sse = new StringBuilder();
                    for (int seq = fromId; seq <= toId; seq++) {
                        sse.append("id: ").append(seq)
                                .append("\nevent: step\ndata: {\"seq\":").append(seq).append("}\n\n");
                    }
                    byte[] sseBytes = sse.toString().getBytes(StandardCharsets.UTF_8);
                    String respHead = "HTTP/1.1 200 OK\r\n"
                            + "Content-Type: text/event-stream; charset=utf-8\r\n"
                            + "Content-Length: " + sseBytes.length + "\r\n"
                            + "Connection: close\r\n\r\n";
                    writeFully(sc, respHead.getBytes(StandardCharsets.ISO_8859_1));
                    writeFully(sc, sseBytes);
                    sc.close();
                }
            } catch (Exception ignored) {
            }
        });
        upstreamThread.setDaemon(true);
        upstreamThread.start();

        NioGatewayServer gw = new NioGatewayServer(
                "127.0.0.1", 0, "http://127.0.0.1:" + upstreamPort,
                1000.0, 1000.0, 5, 5000, 150);
        gw.start();
        try {
            HttpClient client = HttpClient.newHttpClient();
            String streamUrl = "http://127.0.0.1:" + gw.getPort() + "/api/runs/gap-run/events";

            // 1. Stream 520 frames through proxy SSE path -> forces eviction of frames 1..8 from 512-slot ring buffer
            var initialResp = client.send(
                    HttpRequest.newBuilder(URI.create(streamUrl))
                            .header("Accept", "text/event-stream")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            check(initialResp.statusCode() == 200, "initial SSE stream 200");
            List<Integer> initialIds = extractSseIds(initialResp.body());
            check(initialIds.size() == 520 && initialIds.get(0) == 1 && initialIds.get(519) == 520,
                    "expected 520 initial frames 1..520, got count=" + initialIds.size());
            check(gw.sseBuffer.totalBufferedFrames() == 512,
                    "ring buffer should hold 512 bounded frames, got " + gw.sseBuffer.totalBufferedFrames());

            // 2. Reconnect with Last-Event-ID: 3 -> frame 4 was evicted (buffer starts at 9).
            // Gateway MUST NOT replay partial tail 9..520; it MUST delegate Last-Event-ID: 3 cleanly to upstream.
            var gapResp = client.send(
                    HttpRequest.newBuilder(URI.create(streamUrl))
                            .header("Accept", "text/event-stream")
                            .header("Last-Event-ID", "3")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            check(gapResp.statusCode() == 200, "gap reconnect SSE 200");
            check(upstreamSeenLastEventIds.size() == 2 && "3".equals(upstreamSeenLastEventIds.get(1)),
                    "gateway must forward Last-Event-ID=3 to upstream on ring-buffer gap, saw: " + upstreamSeenLastEventIds);
            check(gw.metrics.sseReplaysTotal.get() == 0 && gw.metrics.sseReplayedFramesTotal.get() == 0,
                    "gateway must NOT replay partial non-contiguous buffer tail");

            List<Integer> gapIds = extractSseIds(gapResp.body());
            check(gapIds.size() == 518, "expected 518 contiguous frames (4..521), got " + gapIds.size());
            for (int idx = 0; idx < gapIds.size(); idx++) {
                int expectedId = 4 + idx;
                check(gapIds.get(idx) == expectedId,
                        "frame index " + idx + " expected id=" + expectedId + " got " + gapIds.get(idx));
            }

            // 3. Contrast: reconnect with Last-Event-ID: 518 where 519..521 ARE contiguous in ring buffer.
            var contiguousResp = client.send(
                    HttpRequest.newBuilder(URI.create(streamUrl))
                            .header("Accept", "text/event-stream")
                            .header("Last-Event-ID", "518")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            check(contiguousResp.statusCode() == 200, "contiguous reconnect SSE 200");
            check("521".equals(upstreamSeenLastEventIds.get(2)),
                    "contiguous replay advances upstream Last-Event-ID to 521, saw: " + upstreamSeenLastEventIds);
            check(gw.metrics.sseReplaysTotal.get() == 1 && gw.metrics.sseReplayedFramesTotal.get() == 3,
                    "expected 1 replay of 3 frames (519..521), got replays="
                            + gw.metrics.sseReplaysTotal.get() + " frames=" + gw.metrics.sseReplayedFramesTotal.get());
            List<Integer> contIds = extractSseIds(contiguousResp.body());
            check(contIds.equals(List.of(519, 520, 521, 522)),
                    "expected contiguous replay + upstream tail [519, 520, 521, 522], got " + contIds);

            // 4. Internal gap case: buffer holds 523 and 526 (missing 524..525).
            // Reconnect with Last-Event-ID: 522 MUST stop contiguous replay at 523 and advance upstream to 523.
            gw.sseBuffer.recordFrame("/api/runs/gap-run/events", 523, "step", "id: 523\nevent: step\ndata: {\"seq\":523}\n\n");
            gw.sseBuffer.recordFrame("/api/runs/gap-run/events", 526, "step", "id: 526\nevent: step\ndata: {\"seq\":526}\n\n");
            var internalGapResp = client.send(
                    HttpRequest.newBuilder(URI.create(streamUrl))
                            .header("Accept", "text/event-stream")
                            .header("Last-Event-ID", "522")
                            .GET().build(),
                    HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            check(internalGapResp.statusCode() == 200, "internal gap reconnect SSE 200");
            check("523".equals(upstreamSeenLastEventIds.get(3)),
                    "internal gap must stop contiguous prefix at 523, saw: " + upstreamSeenLastEventIds);
            check(gw.metrics.sseReplaysTotal.get() == 2 && gw.metrics.sseReplayedFramesTotal.get() == 4,
                    "expected only 1 additional replayed frame (523), got replays="
                            + gw.metrics.sseReplaysTotal.get() + " frames=" + gw.metrics.sseReplayedFramesTotal.get());
            List<Integer> internalGapIds = extractSseIds(internalGapResp.body());
            check(internalGapIds.equals(List.of(523, 524, 525, 526)),
                    "expected gap-free [523, 524, 525, 526], got " + internalGapIds);

            System.out.println("[PASS] NioGatewayServer handleProxySse non-contiguous ring-buffer gap delegation");
        } finally {
            gw.stop();
            upstreamThread.interrupt();
            upstreamSsc.close();
        }
    }

    private static void writeFully(SocketChannel sc, byte[] bytes) throws Exception {
        ByteBuffer bb = ByteBuffer.wrap(bytes);
        while (bb.hasRemaining()) {
            sc.write(bb);
        }
    }

    private static List<Integer> extractSseIds(String body) {
        List<Integer> ids = new ArrayList<>();
        for (String line : body.split("\r?\n")) {
            if (line.startsWith("id:")) {
                ids.add(Integer.parseInt(line.substring(3).trim()));
            }
        }
        return ids;
    }

    public static void main(String[] args) throws Exception {
        testTokenBucket();
        testCircuitBreaker();
        testSingleflightCoalescing();
        testSseRingBuffer();
        testLiveNioProxyAndSseReconnect();
        testProxySseRingBufferGapDelegation();
        System.out.println("ALL GATEWAY SELF-TESTS PASSED.");
    }
}
