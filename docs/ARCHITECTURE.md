# LiveHarness Architecture

LiveHarness is a **zero-LangChain, durable event-sourced AI Agent engineering workbench** built to make agent reliability, context KV-Cache physics, MCP routing, security guardrails, and high-concurrency gateway resilience transparent, live-tunable, and objectively verifiable.

## System Topology

```
+-------------------------------------------------------------------------+
|                    LiveHarness Studio (React 19 + TS)                   |
| Flight Control · A/B Comparator · MCP Lab · Eval Arena · Gateway Panel  |
+-----------------------------------+-------------------------------------+
                                    | REST + SSE (Last-Event-ID)
                                    v
+-------------------------------------------------------------------------+
|        Optional JDK 17 Non-Blocking NIO Gateway Sidecar (:8088)         |
| Selector Event Loop · TokenBucket · Singleflight · CircuitBreaker · SSE |
+-----------------------------------+-------------------------------------+
                                    | HTTP/1.1 + SSE Proxy (or Direct :8000)
                                    v
+-------------------------------------------------------------------------+
|                   FastAPI Runtime & SSE Bus (:8000)                     |
|                                                                         |
|  +-----------------------+     +-------------------------------------+  |
|  | Durable AgentRuntime  |<--->| SQLite WAL Event Store & Checkpoints|  |
|  | - ReAct               |     | - runs, events (monotonic seq)      |  |
|  | - Plan-Execute-Verify |     | - checkpoints, tool_idempotency     |  |
|  | - Time-Travel Fork    |     | - eval_runs (API keys redacted)     |  |
|  +-----+-----------+-----+     +-------------------------------------+  |
|        |           |                                                    |
|        |           +--> HookChain (Pre/Post)                            |
|        |                  1. SchemaGuard (Draft-2020-12 Self-Heal)      |
|        |                  2. InjectionGuard (off / warn / block + taint)|
|        |                  3. HitlCoordinator (async JSON arg editing)   |
|        |                                                                |
|        +--> Context Engine & Byte-Level KV-Cache X-Ray                  |
|        |      - Canonical wire ordering: model -> temp -> tools -> msgs |
|        |      - 4 Policies: raw_full, sliding_window, prefix_stable,    |
|        |        structured_working_memory                               |
|        |      - Exact byte LCP + SHA-256 segment hashes                 |
|        |                                                                |
|        +--> Hybrid BM25 + Tag 64-Tool Router                            |
|        |      - Full Dump (64 tools) vs Dynamic Top-K                   |
|        |      - Task-pinned schemas preserve KV prefix across turns     |
|        |                                                                |
|        +--> Async OpenAI-Compatible SSE Client                          |
|        |      - DeepSeek / Qwen / Kimi / OpenAI / Custom (BYOK)         |
|        |      - Local HTTP/SSE Wire Testbed (/wire-testbed/v1)          |
|        |                                                                |
|        +--> ChaosMiddleware + 3 Real Stdio JSON-RPC 2.0 MCP Servers     |
|               - sqlite_server.py   (540-row analytics DB, read-only)    |
|               - workspace_server.py (Path.resolve() sandboxed fs/patch) |
|               - sandbox_server.py   (AST-guarded Python + real pytest)  |
+-------------------------------------------------------------------------+
```

## Core Engineering Decisions

### 1. Event Sourcing & Side-Effect Virtualization
Every step emits strictly monotonic per-run `seq` events persisted in SQLite WAL (`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000`), aligned 1:1 with SSE `id: <seq>`. Any SSE disconnect resumes seamlessly via `Last-Event-ID`.

At the end of every step, `AgentRuntime` stores a `CheckpointRecord` containing `raw_messages`, `compaction_state`, `hook_state`, `routed_tool_names`, `action_history`, and `plan`. When forking a run from step `K`:
- Historical events `seq <= checkpoint.seq` and checkpoints `step <= K` are cloned to the child branch.
- `tool_idempotency` rows for `step <= K` are copied so historical side-effecting tool calls are virtualized via `tool_virtualized` rather than re-mutating the workspace.
- Workspace state is cloned into `data/workspaces/{fork_run_id}/` so Arm A and Arm B mutate isolated directories.

### 2. Wire-Level KV-Cache Prefix X-Ray
Prefix KV-Cache engines (vLLM APC, DeepSeek Context Caching, OpenAI Prompt Caching) require byte/token-identical prefixes across turns. `serialize_wire_payload()` places static fields first (`model -> temperature -> tools -> messages`) and `ToolRouter` pins the routed tool subset per task when `prefix_pinning=true`.
- **`prefix_stable`**: Appends immutable `[FROZEN_CHECKPOINT_EPOCH_k]` blocks only when the active slice crosses `compaction_trigger_ratio * context_window_tokens`, keeping prior epochs untouched so subsequent turns remain strictly append-only.
- **`sliding_window`**: Drops oldest turns from the head once `keep_recent_turns` is exceeded, shifting byte offsets and breaking the KV prefix right after `system + tools`.
- **`structured_working_memory`**: Collapses older verbose tool outputs into a `[WORKING_MEMORY]` JSON block to minimize peak context utilization.

### 3. Defense-in-Depth Guardrails
1. **SchemaGuard**: Validates tool arguments against Draft-2020-12 JSON Schema; returns structured `SchemaValidationError` feedback for self-healing on the next turn.
2. **InjectionGuard**: Scans untrusted tool outputs (`PostToolHook`) for instruction overrides, chat delimiter spoofing, exfiltration directives, and Base64-encoded commands; activates taint tracking so subsequent unverified dangerous sinks (`fs_write_file`, `ops_trigger_rollback`, `sandbox_run_python`) are hard-blocked in `block` mode.
3. **Server-Side Isolation**: `sqlite_server.py` opens SQLite with `?mode=ro` and rejects multi-statement / mutation SQL; `workspace_server.py` enforces canonical `Path.resolve().is_relative_to(root)`; `sandbox_server.py` performs Python AST inspection before isolated subprocess execution.

### 4. Decoupled JDK 17 NIO Gateway Sidecar
Implemented in pure JDK 17 (`javac --release 17`, zero Maven/Gradle, zero `com.sun.net.httpserver`) using a `java.nio.channels.Selector` non-blocking event loop (`OP_ACCEPT`, `OP_READ`, `OP_WRITE` queues) and async `java.net.http.HttpClient` (`HTTP/1.1` keep-alive + SSE frame ring buffer).
