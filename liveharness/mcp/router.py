"""Hybrid BM25 + semantic-tag 64-tool MCP router with Recall@K and token reduction telemetry."""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any, Literal

from liveharness.context.kv_xray import estimate_json_tokens
from liveharness.models import RoutedToolMatch, RoutePlanResult, ToolDefinition

CATALOG_DIR = Path(__file__).resolve().parent / "catalog"
DEFAULT_CATALOG_PATH = CATALOG_DIR / "tool_catalog_64.json"
DEFAULT_QUERIES_PATH = CATALOG_DIR / "tool_routing_eval_queries.json"

SYNONYMS: dict[str, list[str]] = {
    "sqlite": ["sql", "database", "db"],
    "database": ["sql", "sqlite", "tables"],
    "k8s": ["kubernetes", "pod", "pods"],
    "kubernetes": ["k8s", "pod", "pods", "deployment"],
    "pytest": ["test", "tests", "unit", "verify"],
    "tests": ["pytest", "test", "unit"],
    "bugfix": ["patch", "edit", "pytest", "fix"],
    "grep": ["search", "find"],
    "promql": ["prometheus", "metrics", "latency"],
    "prometheus": ["promql", "metrics", "alerts"],
    "p99": ["latency", "traces", "promql"],
    "sev1": ["incident", "incidents", "oncall"],
    "arr": ["crm", "customer", "enterprise"],
    "finops": ["billing", "invoice", "cost"],
    "cve": ["vulnerability", "dependencies", "security"],
    "iam": ["rbac", "permissions", "roles", "security"],
}


def tokenize(text: str) -> list[str]:
    raw_tokens = re.findall(r"[A-Za-z0-9]+", text.replace("_", " ").replace("-", " ").lower())
    out: list[str] = []
    for tok in raw_tokens:
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            stem = tok[:-1]
            out.append(stem)
        else:
            out.append(tok)
        if tok in SYNONYMS:
            out.extend(SYNONYMS[tok])
    return out


def to_openai_tool_schema(tool: ToolDefinition) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


class ToolRouter:
    """BM25 + semantic-tag hybrid router over the 64-tool MCP catalog."""

    def __init__(
        self,
        catalog_path: Path | None = None,
        live_tools: list[ToolDefinition] | None = None,
    ) -> None:
        path = catalog_path or DEFAULT_CATALOG_PATH
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.tools: list[ToolDefinition] = [ToolDefinition.model_validate(item) for item in raw]
        self._tool_map: dict[str, ToolDefinition] = {t.name: t for t in self.tools}

        if live_tools:
            self.merge_live_tools(live_tools)
        self._build_index()

    def merge_live_tools(self, live_tools: list[ToolDefinition]) -> None:
        for lt in live_tools:
            existing = self._tool_map.get(lt.name)
            if existing:
                merged = existing.model_copy(
                    update={
                        "description": lt.description or existing.description,
                        "parameters": lt.parameters or existing.parameters,
                        "server": lt.server,
                        "executable": lt.executable,
                        "dangerous": lt.dangerous,
                        "side_effect": lt.side_effect,
                    }
                )
                self._tool_map[lt.name] = merged
            else:
                self._tool_map[lt.name] = lt
                self.tools.append(lt)
        self.tools = list(self._tool_map.values())
        self._build_index()

    def _build_index(self) -> None:
        self._doc_tf: list[dict[str, float]] = []
        self._doc_len: list[float] = []
        self._df: dict[str, int] = {}
        self._tool_tokens_est: dict[str, int] = {}

        for tool in self.tools:
            tf: dict[str, float] = {}
            for tok in tokenize(tool.name):
                tf[tok] = tf.get(tok, 0.0) + 3.0
            for tag in tool.tags:
                for tok in tokenize(tag):
                    tf[tok] = tf.get(tok, 0.0) + 2.5
            for tok in tokenize(tool.domain):
                tf[tok] = tf.get(tok, 0.0) + 1.8
            for tok in tokenize(tool.description):
                tf[tok] = tf.get(tok, 0.0) + 1.0
            props = (tool.parameters or {}).get("properties") or {}
            for pname, pmeta in props.items():
                pdesc = pmeta.get("description", "") if isinstance(pmeta, dict) else ""
                for tok in tokenize(f"{pname} {pdesc}"):
                    tf[tok] = tf.get(tok, 0.0) + 0.8

            self._doc_tf.append(tf)
            dlen = sum(tf.values()) or 1.0
            self._doc_len.append(dlen)
            for term in tf:
                self._df[term] = self._df.get(term, 0) + 1
            self._tool_tokens_est[tool.name] = estimate_json_tokens(to_openai_tool_schema(tool))

        n = max(1, len(self.tools))
        self._avg_dl = sum(self._doc_len) / n
        self._idf = {
            term: math.log(1.0 + (n - df + 0.5) / (df + 0.5))
            for term, df in self._df.items()
        }
        self._full_dump_tokens = sum(self._tool_tokens_est.values())

    def get_tool(self, name: str) -> ToolDefinition | None:
        return self._tool_map.get(name)

    def route(
        self,
        query: str,
        mode: Literal["full_dump", "dynamic_topk"] = "dynamic_topk",
        top_k: int = 6,
        executable_boost: float = 0.0,
    ) -> RoutePlanResult:
        t0 = time.perf_counter()
        q_tokens = tokenize(query)
        q_unique = list(dict.fromkeys(q_tokens))
        k1 = 1.4
        b = 0.65

        scored: list[tuple[float, ToolDefinition, list[str]]] = []
        for idx, tool in enumerate(self.tools):
            tf_map = self._doc_tf[idx]
            dl = self._doc_len[idx]
            score = 0.0
            matched: list[str] = []
            for qt in q_unique:
                tf = tf_map.get(qt, 0.0)
                if tf > 0:
                    idf = self._idf.get(qt, 0.0)
                    denom = tf + k1 * (1.0 - b + b * (dl / self._avg_dl))
                    score += idf * ((tf * (k1 + 1.0)) / denom)
                    matched.append(qt)
            if tool.name.lower() in query.lower():
                score += 6.0
                if tool.name not in matched:
                    matched.append(tool.name)
            if executable_boost > 0.0 and tool.executable:
                score += executable_boost
            scored.append((score, tool, matched))

        scored.sort(key=lambda item: (-item[0], not item[1].executable, item[1].name))

        if mode == "full_dump":
            selected_tuples = scored
        else:
            selected_tuples = scored[: max(1, min(top_k, len(scored)))]

        selected_tools = [t for _, t, _ in selected_tuples]
        routed_tokens = sum(self._tool_tokens_est[t.name] for t in selected_tools)
        reduction = (
            round(((self._full_dump_tokens - routed_tokens) / max(1, self._full_dump_tokens)) * 100.0, 2)
            if mode == "dynamic_topk"
            else 0.0
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        matches = [
            RoutedToolMatch(
                name=t.name,
                domain=t.domain,
                score=round(s, 3),
                server=t.server,
                dangerous=t.dangerous,
                executable=t.executable,
                matched_terms=m[:8],
                estimated_tokens=self._tool_tokens_est[t.name],
            )
            for s, t, m in selected_tuples
        ]

        return RoutePlanResult(
            query=query,
            mode=mode,
            top_k=top_k,
            total_catalog_tools=len(self.tools),
            selected_tools=selected_tools,
            matches=matches,
            full_dump_tokens=self._full_dump_tokens,
            routed_tokens=routed_tokens,
            token_reduction_pct=reduction,
            latency_ms=elapsed_ms,
        )

    def evaluate_benchmark(
        self,
        queries_path: Path | None = None,
        k_values: tuple[int, ...] = (1, 3, 5, 6, 8),
    ) -> dict[str, Any]:
        qpath = queries_path or DEFAULT_QUERIES_PATH
        dataset = json.loads(qpath.read_text(encoding="utf-8"))
        metrics_by_k: dict[str, dict[str, float]] = {}
        latencies: list[float] = []
        mrr_sum = 0.0

        for item in dataset:
            res = self.route(item["query"], mode="dynamic_topk", top_k=len(self.tools))
            latencies.append(res.latency_ms)
            ranked_names = [m.name for m in res.matches]
            rel_set = set(item["relevant"])
            for rank_idx, name in enumerate(ranked_names, start=1):
                if name in rel_set:
                    mrr_sum += 1.0 / rank_idx
                    break

        for k in k_values:
            recall_sum = 0.0
            hit_count = 0
            token_reductions: list[float] = []
            for item in dataset:
                res = self.route(item["query"], mode="dynamic_topk", top_k=k)
                top_names = {m.name for m in res.matches}
                rel = set(item["relevant"])
                recall = len(top_names & rel) / max(1, len(rel))
                recall_sum += recall
                if top_names & rel:
                    hit_count += 1
                token_reductions.append(res.token_reduction_pct)
            n = max(1, len(dataset))
            metrics_by_k[f"top_{k}"] = {
                "k": k,
                "recall_at_k": round(recall_sum / n, 4),
                "hit_rate_at_k": round(hit_count / n, 4),
                "avg_routed_tokens": int(
                    round(self._full_dump_tokens * (1.0 - (sum(token_reductions) / n) / 100.0))
                ),
                "avg_token_reduction_pct": round(sum(token_reductions) / n, 2),
            }

        return {
            "catalog_size": len(self.tools),
            "query_count": len(dataset),
            "full_dump_tokens": self._full_dump_tokens,
            "mrr": round(mrr_sum / max(1, len(dataset)), 4),
            "avg_latency_ms": round(sum(latencies) / max(1, len(latencies)), 3),
            "metrics_by_k": metrics_by_k,
        }
