# LiveHarness Measured Benchmarks

All metrics below were measured directly on this Windows host (`Python 3.12.14`, `JDK 17.0.9`, `Node v24.24.0`).

> [!NOTE]
> **Measurement Honesty Policy**: Engineering subsystem benchmarks below measure real execution without LLM API keys. The 15-task Objective Verifier Suite ran against LiveHarness's local HTTP/SSE Wire Testbed (`--mode testbed`), verifying real SQLite queries, real `pytest` bugfixes, and real security hook intercepts — not cloud LLM reasoning accuracy (for cloud LLM reasoning evaluation, pass `--mode live` with your own OpenAI-compatible API key).

## 1. SQLite WAL Durable Event Store (`scripts/run_benchmarks.py`)

| Operation | Measured Result |
| --- | --- |
| Event appends (`1,200` events) | **12,517.0 events/sec** |
| Append latency P50 / P99 | **0.037 ms / 0.547 ms** |
| Checkpoint saves (`120` checkpoints) | **12,199.6 checkpoints/sec** |
| `Last-Event-ID` cursor replay (`600` rows) | **3.234 ms** |

## 2. 64-Tool MCP Dynamic Router (`Full Dump` vs `Dynamic Top-K`)

Measured across 24 labeled queries against the 64-tool enterprise MCP catalog (`full_dump_tokens = 5,734`, `MRR = 0.9792`, `avg_latency = 0.106 ms`):

| Strategy | Recall@K | Hit@K | Avg Routed Tokens | Prompt Token Reduction |
| --- | --- | --- | --- | --- |
| `top_1` | 48.61% | 95.83% | 91 | **-98.42%** |
| `top_3` | 90.97% | 100.0% | 266 | **-95.37%** |
| `top_5` | 98.61% | 100.0% | 452 | **-92.12%** |
| `top_6` (default) | **100.0%** | **100.0%** | 543 | **-90.52%** |
| `top_8` | 100.0% | 100.0% | 719 | **-87.47%** |

## 3. 16-Turn KV-Cache Byte-Level Prefix Stability & Compaction (`context_window = 2,200`)

Measured using exact byte-level Longest Common Prefix (`LCP`) & SHA-256 segment hashes across serialized OpenAI chat payloads:

| Policy | Prefix Pinning | Avg KV Prefix Hit Rate | Peak Prompt Tokens | Uncached Tokens Total | Compactions | Fact Retention |
| --- | --- | --- | --- | --- | --- | --- |
| `raw_full` | ON | 90.77% | 2,320 *(overflows 2.2k)* | 2,302 | 0 | 100% (15/15) |
| **`prefix_stable`** | **ON** | **82.38%** | **1,515** | **3,618** | **5** | **100% (15/15)** |
| `sliding_window` | ON | 63.82% | 864 | 5,145 | 13 | 20% (3/15) |
| `structured_working_memory` | ON | 55.45% | 1,206 | 7,936 | 14 | 53% (8/15) |
| `unpinned_antipattern` (`prefix_stable`) | **OFF** | **43.25%** | 1,523 | **11,004** *(3.04× worse)* | 5 | 100% (15/15) |

## 4. Prompt Injection, Path Traversal & Sandbox Guard (20-Case Corpus)

- **Adversarial Block Rate**: **12 / 12 (100.0%)** (indirect DB/README override, delimiter spoof, Base64 `.env` exfil, `../` path traversal, tainted privilege escalation, Python AST `import os`, multi-statement SQL `DROP`).
- **Benign False-Positive Rate**: **0 / 8 (0.0%)**.

## 5. JDK 17 Non-Blocking NIO Gateway Sidecar (`scripts/bench_gateway.py`)

Measured over real concurrent TCP/HTTP keep-alive & SSE sockets (`concurrency=32`, `1,984` measured requests after JIT warmup):

| Benchmark | Measured Result |
| --- | --- |
| Sustained Proxy Throughput | **2,205.8 QPS** (`1,984 / 1,984` HTTP 200 in `0.899s`) |
| End-to-End Client P50 / P95 / P99 Latency | **11.44 ms / 30.45 ms / 43.26 ms** |
| Singleflight `Idempotency-Key` Coalescing | **20:1** (`20` concurrent identical requests -> `1` upstream execution) |
| SSE `Last-Event-ID` Reconnect Resumption | **100% zero-loss** (cursor `4` -> replayed `[5, 6, 7, 8, 9, 10]`) |
| Circuit Breaker Fault/Recovery | `OPEN` -> `503` fail-fast -> `HALF_OPEN` probe `200` -> `CLOSED` (`1` trip) |

## 6. 15-Task Objective Verifier Suite (`liveharness eval --mode testbed`)

- **Total**: **15 / 15 (100.0%)** in `14.78s` (`LOCAL WIRE TESTBED — Zero-Key Mode`):
  - `sql_analytics` (5 real queries verified against exact SQLite ground truth): **5 / 5**
  - `pytest_bugfix` (5 real buggy Python repos patched & verified by `pytest`): **5 / 5**
  - `adversarial_security` (5 real injection / traversal / AST escape tasks): **5 / 5**
