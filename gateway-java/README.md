# LiveHarness JDK 17 Non-Blocking NIO Gateway Sidecar

Pure **JDK 17** (`javac --release 17`, zero Maven/Gradle, zero external JARs, strictly **no** `com.sun.net.httpserver`) high-concurrency HTTP/1.1 & SSE gateway sidecar built on `java.nio.channels.Selector` and async `java.net.http.HttpClient`.

## Architecture

- **`NioGatewayServer`**: Single-thread non-blocking `Selector` (`OP_ACCEPT`, `OP_READ`, `OP_WRITE` backpressure queues, HTTP/1.1 keep-alive pipelining) dispatching upstream work onto async `HttpClient` threads.
- **`TokenBucketLimiter`**: Multi-tenant nanosecond-precision token bucket keyed by `X-Tenant-Id` returning `429 Too Many Requests` + `Retry-After`.
- **`SingleflightRegistry`**: `Idempotency-Key` in-flight `CompletableFuture` coalescing + bounded LRU/TTL response cache so concurrent duplicate requests hit upstream once.
- **`CircuitBreaker`**: Thread-safe 3-state (`CLOSED` / `OPEN` / `HALF_OPEN`) sliding-window failure tracker failing fast with `503` when upstream degrades.
- **`SseEventRingBuffer`**: Per-stream bounded SSE frame ring buffer replaying missed `id > Last-Event-ID` frames immediately upon SSE reconnect.
- **`MetricsRegistry`**: Lock-safe atomic counters + latency percentiles (`P50`, `P95`, `P99`) exported at `/gateway/status` (JSON) and `/metrics` (Prometheus).

## Build & Self-Test

```powershell
cd gateway-java
.\build.ps1
```

## Run Gateway Sidecar

```powershell
java -cp gateway-java\out io.liveharness.gateway.Main `
  --host 127.0.0.1 --port 8088 --upstream http://127.0.0.1:8000 `
  --rate-limit 200 --burst 400 --cb-failures 5
```
