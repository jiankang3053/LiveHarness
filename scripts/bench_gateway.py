"""Real concurrent asyncio benchmark against the JDK 17 Non-Blocking NIO Gateway."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "gateway-java" / "out"
BENCH_OUT = ROOT / "data" / "benchmarks" / "gateway_latest.json"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TinyAsyncUpstream:
    """Minimal pure-asyncio HTTP/1.1 upstream to measure gateway overhead and circuit breaker cleanly."""

    def __init__(self) -> None:
        self.hits = 0
        self.fail_mode = False
        self.slow_delay_sec = 0.0
        self._server: asyncio.Server | None = None
        self.port = 0

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                raw = await reader.readuntil(b"\r\n\r\n")
                self.hits += 1
                if self.slow_delay_sec > 0:
                    await asyncio.sleep(self.slow_delay_sec)
                if self.fail_mode:
                    body = b'{"error":"upstream_simulated_503"}'
                    head = (
                        b"HTTP/1.1 503 Service Unavailable\r\n"
                        b"Content-Type: application/json\r\n"
                        + f"Content-Length: {len(body)}\r\nConnection: keep-alive\r\n\r\n".encode()
                    )
                else:
                    body = json.dumps({"ok": True, "hits": self.hits}).encode()
                    head = (
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Type: application/json\r\n"
                        + f"Content-Length: {len(body)}\r\nConnection: keep-alive\r\n\r\n".encode()
                    )
                writer.write(head + body)
                await writer.drain()
                if b"connection: close" in raw.lower():
                    break
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def start(self) -> int:
        self._server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            if hasattr(self._server, "close_clients"):
                self._server.close_clients()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=1.5)
            except TimeoutError:
                if hasattr(self._server, "abort_clients"):
                    self._server.abort_clients()


async def run_gateway_benchmark() -> dict[str, Any]:
    if not (OUT_DIR / "io" / "liveharness" / "gateway" / "Main.class").exists():
        raise RuntimeError("Java gateway not compiled. Run .\\gateway-java\\build.ps1 first.")

    upstream = TinyAsyncUpstream()
    upstream_port = await upstream.start()
    gw_port = _free_port()

    proc = subprocess.Popen(
        [
            "java",
            "-cp",
            str(OUT_DIR),
            "io.liveharness.gateway.Main",
            "--host",
            "127.0.0.1",
            "--port",
            str(gw_port),
            "--upstream",
            f"http://127.0.0.1:{upstream_port}",
            "--rate-limit",
            "5000",
            "--burst",
            "5000",
            "--cb-failures",
            "4",
            "--cb-window-ms",
            "5000",
            "--cb-open-ms",
            "250",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    base = f"http://127.0.0.1:{gw_port}"
    try:
        # Wait for readiness (trust_env=False bypasses Windows system HTTP proxy for loopback)
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            for _ in range(30):
                try:
                    r = await client.get(f"{base}/health")
                    if r.status_code == 200:
                        break
                except Exception:
                    await asyncio.sleep(0.1)

        # 1. Sustained concurrent proxy throughput test (2000 HTTP/1.1 keep-alive requests, concurrency=32)
        total_reqs = 2000
        concurrency = 32
        reqs_per_worker = total_reqs // concurrency
        latencies_ms: list[float] = []
        ok_count = 0

        async def _keepalive_worker(worker_id: int) -> None:
            nonlocal ok_count
            r, w = await asyncio.open_connection("127.0.0.1", gw_port)
            try:
                sock = w.get_extra_info("socket")
                if sock is not None:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                for j in range(reqs_per_worker):
                    req = (
                        f"GET /api/bench?w={worker_id}&j={j} HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{gw_port}\r\n"
                        f"X-Tenant-Id: tenant-{worker_id % 4}\r\n"
                        f"Connection: keep-alive\r\n\r\n"
                    ).encode("ascii")
                    t0 = time.perf_counter()
                    w.write(req)
                    await w.drain()
                    head = await r.readuntil(b"\r\n\r\n")
                    status_line = head.split(b"\r\n", 1)[0]
                    cl = 0
                    for hline in head.decode("latin1").split("\r\n")[1:]:
                        if hline.lower().startswith("content-length:"):
                            cl = int(hline.split(":", 1)[1].strip())
                    if cl > 0:
                        await r.readexactly(cl)
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                    if b" 200 " in status_line:
                        ok_count += 1
            finally:
                w.close()
                try:
                    await w.wait_closed()
                except Exception:
                    pass

        # Warm up JIT for 64 requests before measuring
        await _keepalive_worker(99)
        ok_count = 0
        latencies_ms.clear()

        t_load0 = time.perf_counter()
        await asyncio.gather(*[_keepalive_worker(i) for i in range(concurrency)])
        load_elapsed = time.perf_counter() - t_load0

        measured_total = len(latencies_ms)
        sorted_lat = sorted(latencies_ms)
        qps = round(measured_total / max(0.0001, load_elapsed), 1)
        p50 = round(sorted_lat[len(sorted_lat) // 2], 2)
        p95 = round(sorted_lat[int(len(sorted_lat) * 0.95)], 2)
        p99 = round(sorted_lat[int(len(sorted_lat) * 0.99)], 2)

        async with httpx.AsyncClient(
            limits=httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency),
            timeout=10.0,
            trust_env=False,
        ) as client:

            # 2. Singleflight coalescing (20 simultaneous in-flight identical requests -> 1 upstream call)
            upstream.hits = 0
            upstream.slow_delay_sec = 0.08
            sf_tasks = [
                client.get(
                    f"{base}/api/slow-sf",
                    headers={"Idempotency-Key": "bench-sf-001", "X-Tenant-Id": "sf-tenant"},
                )
                for _ in range(20)
            ]
            sf_resps = await asyncio.gather(*sf_tasks)
            sf_ok = sum(1 for r in sf_resps if r.status_code == 200)
            sf_upstream_hits = upstream.hits
            upstream.slow_delay_sec = 0.0

            # 3. SSE Last-Event-ID 100% frame resumption test (publish 10 frames, resume from id=4 -> expect 5..10)
            for seq in range(1, 11):
                await client.post(
                    f"{base}/gateway/sse-publish/bench-stream?id={seq}",
                    content=json.dumps({"seq": seq}),
                )
            sse_r = await client.get(
                f"{base}/gateway/sse-stream/bench-stream?close_after_replay=true",
                headers={"Last-Event-ID": "4"},
            )
            replayed_ids = [
                int(line.split(":", 1)[1].strip())
                for line in sse_r.text.splitlines()
                if line.startswith("id:")
            ]

            # 4. Circuit Breaker trip & recovery
            upstream.fail_mode = True
            for i in range(4):
                await client.get(f"{base}/api/cb-trip-{i}")
            tripped_resp = await client.get(f"{base}/api/cb-fast-fail")
            upstream.fail_mode = False
            await asyncio.sleep(0.32)
            recovered_resp = await client.get(f"{base}/api/cb-recover")

            status_json = (await client.get(f"{base}/gateway/status")).json()

        report = {
            "engine": "JDK17_NIO_SELECTOR",
            "throughput_test": {
                "requests": measured_total,
                "concurrency": concurrency,
                "ok_count": ok_count,
                "elapsed_sec": round(load_elapsed, 3),
                "qps": qps,
                "p50_ms": p50,
                "p95_ms": p95,
                "p99_ms": p99,
            },
            "singleflight_coalescing": {
                "concurrent_identical_requests": 20,
                "http_200_responses": sf_ok,
                "upstream_calls_executed": sf_upstream_hits,
                "reduction_ratio": f"{20}:{sf_upstream_hits}",
            },
            "sse_last_event_id_resumption": {
                "published_frames": 10,
                "resume_cursor": 4,
                "replayed_ids": replayed_ids,
                "expected_ids": [5, 6, 7, 8, 9, 10],
                "zero_loss": replayed_ids == [5, 6, 7, 8, 9, 10],
            },
            "circuit_breaker": {
                "fast_fail_status": tripped_resp.status_code,
                "half_open_recovery_status": recovered_resp.status_code,
                "final_state": status_json.get("circuit_breaker_state"),
                "trips": status_json.get("circuit_breaker_trips"),
            },
            "gateway_metrics": status_json,
        }
        BENCH_OUT.parent.mkdir(parents=True, exist_ok=True)
        BENCH_OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        await upstream.stop()


def main() -> None:
    report = asyncio.run(run_gateway_benchmark())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
