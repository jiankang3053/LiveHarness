# LiveHarness

**Zero-LangChain Durable Event-Sourced AI Agent Harness, Byte-Level KV-Cache Prefix X-Ray, Stdio JSON-RPC 2.0 MCP Router, Objective Verifier Arena & Optional JDK 17 NIO Gateway Sidecar.**

[中文文档 (README_CN.md)](./README_CN.md) · [Architecture](./docs/ARCHITECTURE.md) · [Measured Benchmarks](./docs/BENCHMARKS.md)

---

## Why LiveHarness?

Most demo agent frameworks hide execution behind opaque abstractions (`LangChain`/`AutoGen`), break prefix KV-Caching on every turn, dump dozens of tool schemas blindly into prompts, and rely on LLM-as-a-judge grades. **LiveHarness** replaces magic with observable, live-tunable systems engineering:

- **Zero-LangChain Durable Event Loop**: Supports both **`ReAct`** and **`Plan-Execute-Verify`** with 4-fold circuit breakers (`max_steps`, `token_budget`, `cost_cap_usd`, `repeat_loop_threshold`), SQLite WAL event sourcing (`12,517.0 events/sec`), `Last-Event-ID` SSE cursor replay, and post-step checkpoints.
- **Time-Travel Forking & Side-Effect Virtualization**: Fork from any historical checkpoint step with altered harness settings; previously executed side-effecting tool calls (`step <= forked_from_step`) are virtualized from `tool_idempotency` without re-mutating state, then compared in the **A/B Fork Comparator**.
- **Byte-Level SHA-256 KV-Cache X-Ray**: Computes exact Longest Common Prefix (`LCP`) bytes and SHA-256 segment hashes across canonical wire payloads (`model -> temperature -> tools -> messages`), comparing `raw_full`, `sliding_window`, immutable-epoch `prefix_stable` (**82.38% KV hit rate, 100% fact retention**), and `structured_working_memory`.
- **3 Real Stdio JSON-RPC 2.0 MCP Servers + 64-Tool Dynamic Router**: Subprocess MCP servers (`sqlite_server`, `workspace_server`, `sandbox_server`) + hybrid BM25/tag router cutting tool schema tokens by **90.52%** (`5,734 -> 543` tokens at **100% Recall@6**, `0.106 ms`).
- **Composable Security Guardrails & Async HITL**: Strict Draft-2020-12 JSON Schema self-healing (`SchemaGuard`), multi-layer prompt injection + Base64 + taint-escalation defense (`12/12` blocked, `0%` false positives), canonical `Path.resolve()` confinement, AST Python sandbox guard, and pause/edit/approve HITL drawer.
- **Honest Zero-Key Wire Testbed + Live BYOK**: Ships a genuine local `/wire-testbed/v1/chat/completions` HTTP/SSE server (clearly badged `LOCAL WIRE TESTBED (Zero-Key)`) alongside `DeepSeek`, `Qwen`, `Kimi`, `OpenAI`, and `Custom` OpenAI-compatible BYOK support.
- **Optional JDK 17 Non-Blocking NIO Gateway Sidecar**: Pure `java.nio.channels.Selector` + async `HttpClient` (`2,205.8 QPS`, `43.26 ms P99`, `20:1` Singleflight coalescing, 3-state Circuit Breaker, multi-tenant Token Bucket, and `Last-Event-ID` SSE frame ring buffer — zero Maven/Gradle, zero `com.sun.net.httpserver`).

---

## Measured Engineering Benchmarks

All measurements below were collected directly on Windows (`Python 3.12.14`, `JDK 17.0.9`). See [docs/BENCHMARKS.md](./docs/BENCHMARKS.md) for full methodology and separation between offline deterministic tests and live BYOK LLM evaluation.

| Subsystem | Metric | Measured Result |
| --- | --- | --- |
| **SQLite WAL Store** | Append throughput / P99 | **12,517.0 ev/s** · **0.547 ms P99** |
| **64-Tool MCP Router** | Recall@6 / Prompt token savings | **100.0% Recall@6** · **-90.52% tokens** (`0.106 ms`) |
| **KV-Cache `prefix_stable`** | 16-turn byte LCP hit / fact retention | **82.38% hit** · **100% facts** *(vs 43.25% unpinned)* |
| **Security & AST Guard** | Adversarial block / Benign FP | **100.0% (12/12)** · **0.0% FP (0/8)** |
| **JDK 17 NIO Gateway** | Concurrency=32 QPS / P99 | **2,205.8 QPS** · **43.26 ms P99** |
| **Gateway Singleflight & SSE** | Coalescing / Frame resume | **20:1 coalesced** · **100% zero-loss replay** |
| **Objective Verifier Arena** | 15 SQL + Pytest + Security tasks (`testbed`) | **15 / 15 (100.0%)** in `14.78s` |

---

## Quick Start (Windows PowerShell)

### 1. Python Backend & Studio UI

```powershell
# Pin Python 3.12 and install dependencies
uv venv --python 3.12
uv pip install -e ".[dev]"

# Build the React 19 + Vite frontend bundle
cd web
pnpm install
pnpm build
cd ..

# Launch LiveHarness Studio (http://127.0.0.1:8000)
.\.venv\Scripts\python.exe -m liveharness.cli serve --host 127.0.0.1 --port 8000
```

Or use the one-command launcher:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_dev.ps1
```

### 2. Optional JDK 17 NIO Gateway Sidecar

```powershell
# Compile & run pure JDK 17 self-tests
powershell -ExecutionPolicy Bypass -File .\gateway-java\build.ps1

# Launch with gateway sidecar on :8088 -> :8000
powershell -ExecutionPolicy Bypass -File .\scripts\start_dev.ps1 -WithJavaGateway
```

### 3. Run Verifiers, Tests & Benchmarks

```powershell
# Python unit & integration tests + lint
.\.venv\Scripts\ruff.exe check liveharness tests scripts
.\.venv\Scripts\python.exe -m pytest -v

# Frontend typecheck & Vitest tests
cd web; pnpm typecheck; pnpm test; cd ..

# 15-Task Objective Verifier Suite (zero-key wire testbed or BYOK live mode)
.\.venv\Scripts\python.exe -m liveharness.cli eval --mode testbed
# .\.venv\Scripts\python.exe -m liveharness.cli eval --mode live --preset deepseek --api-key $env:DEEPSEEK_API_KEY

# Offline & NIO Gateway benchmarks
.\.venv\Scripts\python.exe .\scripts\run_benchmarks.py
.\.venv\Scripts\python.exe .\scripts\bench_gateway.py
```

---

## Repository Layout

```text
LiveHarness/
├── liveharness/
│   ├── config.py, models.py          # Pydantic config & domain schemas
│   ├── storage/event_store.py        # SQLite WAL event sourcing, checkpoints, idempotency
│   ├── context/compactor.py          # 4 compaction strategies (epoch-frozen prefix_stable)
│   ├── context/kv_xray.py            # Byte-level LCP + SHA-256 segment X-Ray
│   ├── mcp/protocol.py, router.py    # Async stdio JSON-RPC 2.0 client & 64-tool BM25 router
│   ├── mcp/servers/                  # sqlite_server.py, workspace_server.py, sandbox_server.py
│   ├── hooks/                        # SchemaGuard, InjectionGuard, async HitlCoordinator
│   ├── chaos/middleware.py           # Seeded fault injection & exponential backoff retry
│   ├── llm/client.py, wire_testbed.py# OpenAI-compatible SSE client & zero-key wire testbed
│   ├── runtime/engine.py, comparator.py # ReAct / Plan-Execute-Verify / Fork / A/B diff
│   ├── evals/                        # 540-row SQLite DB, 5 buggy Python repos, 15 verifier tasks
│   ├── benchmarks.py                 # Offline deterministic benchmark runner
│   └── server/app.py, cli.py         # FastAPI REST + Last-Event-ID SSE & Typer CLI
├── gateway-java/                     # Pure JDK 17 Selector NIO gateway sidecar + GatewaySelfTest
├── web/                              # React 19 + TS + Tailwind v4 5-view Visual Workbench
├── tests/                            # Pytest suite
├── scripts/                          # run_benchmarks.py, bench_gateway.py, start_dev.ps1
└── docs/                             # ARCHITECTURE.md, BENCHMARKS.md
```

## License

MIT License — see [LICENSE](./LICENSE).
