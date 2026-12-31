# LiveHarness

**零 LangChain、事件溯源持久化 AI Agent 运行时、字节级 KV-Cache 前缀 X-Ray、真实 Stdio MCP 路由、客观验证评测场与纯 JDK 17 NIO 高并发网关。**

[English README](./README.md) · [系统架构](./docs/ARCHITECTURE.md) · [实测基准报告](./docs/BENCHMARKS.md)

---

## 核心工程特性

**LiveHarness** 专为解决真实生产环境 Agent 的可靠性、上下文 KV-Cache 命中率、海量工具检索开销、注入安全与网关高并发容错而构建，不依赖任何重型黑盒编排框架：

1. **事件溯源 Agent 运行时（ReAct & Plan-Execute-Verify）**
   - 内置四重熔断器（`max_steps`、`token_budget`、`cost_cap_usd`、重复动作死循环检测）。
   - 全量执行事件写入 SQLite WAL（`12,517.0 events/sec`），严格单调 `seq` 与 SSE `Last-Event-ID` 游标对齐，断线秒级零丢帧续传。
   - **时间旅行分叉（Time-Travel Fork）与副作用虚拟化**：可从任意历史 Checkpoint 一键分叉并切换策略；分叉点之前的工具调用通过 `tool_idempotency` 自动虚拟化回放，不重复触发文件系统或外部副作用，并支持在 **A/B 对比台** 精确对比差异。

2. **字节级 SHA-256 KV-Cache Prefix X-Ray 与上下文压缩**
   - 按 `model -> temperature -> tools -> messages` 规范序序列化真实 HTTP 报文，计算逐轮精确字节最长公共前缀（LCP）与分段 SHA-256 哈希。
   - 对比 4 种工业级压缩策略：`raw_full`、`sliding_window`、**不可变纪元 `prefix_stable`（82.38% 前缀命中率 + 100% 事实留存）** 与 `structured_working_memory`；直观复现关闭 `prefix_pinning` 时命中率骤降至 **43.25%**（未缓存 Token 暴增 **3.04×**）的反模式。

3. **3 个真实 Stdio JSON-RPC 2.0 MCP Server + 64 工具动态路由**
   - 真实拉起独立子进程 MCP 服务：`sqlite_server.py`（540 行分析库严格只读防护）、`workspace_server.py`（`Path.resolve()` 路径穿越防御）、`sandbox_server.py`（Python AST 危险导入拦截 + 真实 `pytest` 执行）。
   - 混合 BM25 + 语义标签路由器在 64 工具目录上实现 **Recall@6 = 100.0%**（`0.106 ms`），Prompt 工具 Schema Token 从 `5,734` 降至 `543`（**-90.52%**）。

4. **可组合 Pre/Post Hook 防护链 + Chaos + 交互式 HITL**
   - `SchemaGuard`（Draft-2020-12 严格校验 + 结构化自愈提示）、`InjectionGuard`（`off/warn/block` 三档、Base64 载荷解码、污点追踪防提权：**12/12 拦截，0% 误报**）、可交互 **HITL 审批抽屉（支持实时编辑 JSON 参数后放行）** 以及带指数退避的 `ChaosMiddleware` 故障注入器。

5. **诚实隔离的零密钥 Wire Testbed 与 Live BYOK 模式**
   - 内置本地 `/wire-testbed/v1/chat/completions` HTTP/SSE 协议测试台（UI 与报告明确标注 `LOCAL WIRE TESTBED (Zero-Key)`），零 API Key 即可端到端跑通全部功能与 15 项客观验证任务；同时支持一键切换 `DeepSeek`、`Qwen`、`Kimi`、`OpenAI` 及自定义 OpenAI 兼容接口（API Key 永不落盘至 SQLite）。

6. **可选纯 JDK 17 非阻塞 NIO 网关侧车 (`gateway-java/`)**
   - 零 Maven/Gradle、严禁 `com.sun.net.httpserver`，纯手写 `Selector` 事件循环 + 异步 `HttpClient`：实测并发 32 下 **2,205.8 QPS**、**P99 43.26 ms**、`Idempotency-Key` Singleflight **20:1 合并**、三态熔断器自动恢复与 **100% 零丢帧** SSE `Last-Event-ID` 断线续传。

---

## 本机实测性能数据

以下数据均在当前 Windows 机器（`Python 3.12.14`、`JDK 17.0.9`）实测采集，离线工程指标与本地 Wire Testbed 客观验证严格区分于云端大模型推理评测：

| 模块 | 测量指标 | 实测结果 |
| --- | --- | --- |
| **SQLite WAL 存储** | 写入吞吐 / P99 延迟 | **12,517.0 events/s** · **0.547 ms P99** |
| **64 工具动态路由** | Recall@6 / Token 节省 | **100.0% Recall@6** · **-90.52% tokens** (`0.106 ms`) |
| **KV-Cache `prefix_stable`** | 16 轮前缀命中 / 事实留存 | **82.38% 命中** · **100% 留存** *(对比未固定前缀 43.25%)* |
| **安全与沙箱防护** | 注入拦截率 / 正常误报率 | **100.0% (12/12)** · **0.0% FP (0/8)** |
| **JDK 17 NIO 网关** | 32 并发吞吐 / P99 延迟 | **2,205.8 QPS** · **43.26 ms P99** |
| **Singleflight 与 SSE 续传** | 请求合并比 / 帧重放完整性 | **20:1 合并** · **100% 零丢帧** |
| **客观验证评测集** | 15 题（SQL + Pytest + 安全） | **15 / 15 (100.0%)** (`14.78s`, Wire Testbed) |

---

## 快速启动

```powershell
# 1. 创建 Python 3.12 环境并安装依赖
uv venv --python 3.12
uv pip install -e ".[dev]"

# 2. 构建 React 19 前端
cd web; pnpm install; pnpm build; cd ..

# 3. 编译纯 JDK 17 NIO 网关并运行自检
powershell -ExecutionPolicy Bypass -File .\gateway-java\build.ps1

# 4. 一键启动 Studio（含可选 Java NIO 网关侧车）
powershell -ExecutionPolicy Bypass -File .\scripts\start_dev.ps1 -WithJavaGateway
```

访问 `http://127.0.0.1:8000` 即可打开 5 视图交互式控制台（Flight Control / A/B Fork Comparator / MCP & Tool Router Lab / Eval & Verifier Arena / Java 17 NIO Gateway）。
