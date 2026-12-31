"""Async OpenAI-compatible SSE client capturing exact serialized wire payloads."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI

from liveharness.config import PROVIDER_PRESETS, ProviderConfig
from liveharness.context.kv_xray import estimate_tokens, serialize_wire_payload
from liveharness.llm.wire_testbed import wire_testbed_router
from liveharness.models import ToolCallRequest


def create_local_wire_asgi_app() -> FastAPI:
    app = FastAPI(title="LiveHarness Wire Testbed")
    app.include_router(wire_testbed_router, prefix="/wire-testbed")
    return app


_SHARED_TESTBED_APP = create_local_wire_asgi_app()


@dataclass
class LlmChatResult:
    content: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    provider_cached_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    wire_payload_bytes: bytes = b""
    mode_badge: str = "LOCAL_WIRE_TESTBED"


class AsyncLlmClient:
    """Streams /v1/chat/completions over real HTTP/SSE (or ASGI HTTP transport in testbed mode)."""

    def __init__(self, timeout_sec: float = 60.0) -> None:
        self.timeout_sec = timeout_sec

    async def stream_chat(
        self,
        provider: ProviderConfig,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        gateway_url: str | None = None,
        use_gateway: bool = False,
        on_token: Callable[[str], Awaitable[None]] | None = None,
    ) -> LlmChatResult:
        use_testbed = provider.is_wire_testbed()
        model = provider.model or ("liveharness-wire-v1" if use_testbed else "deepseek-chat")
        temperature = provider.temperature

        # Pre-compute canonical wire payload bytes for exact KV-cache byte prefix analysis
        wire_dict: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
        }
        if tools:
            wire_dict["tools"] = tools
        wire_dict["messages"] = messages
        wire_dict["stream"] = True

        canonical_prefix_bytes = serialize_wire_payload(
            model=model,
            messages=messages,
            tools=tools,
            temperature=temperature,
        )
        wire_json_bytes = json.dumps(wire_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if not use_testbed and provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"

        if use_testbed:
            if use_gateway and gateway_url:
                url = gateway_url.rstrip("/") + "/wire-testbed/v1/chat/completions"
                is_local = "127.0.0.1" in url or "localhost" in url
                client_ctx = httpx.AsyncClient(timeout=self.timeout_sec, trust_env=not is_local)
            else:
                url = "http://testbed.local/wire-testbed/v1/chat/completions"
                transport = httpx.ASGITransport(app=_SHARED_TESTBED_APP)
                client_ctx = httpx.AsyncClient(transport=transport, timeout=self.timeout_sec)
            mode_badge = "LOCAL_WIRE_TESTBED"
        else:
            base = (provider.base_url or PROVIDER_PRESETS.get(provider.preset, {}).get("base_url", "")).rstrip("/")
            if use_gateway and gateway_url:
                base = gateway_url.rstrip("/") + "/v1"
                url = f"{base}/chat/completions"
            else:
                url = f"{base}/chat/completions"
            is_local = "127.0.0.1" in url or "localhost" in url
            client_ctx = httpx.AsyncClient(timeout=self.timeout_sec, trust_env=not is_local)
            mode_badge = f"LIVE_LLM:{provider.preset}"

        t0 = time.perf_counter()
        content_parts: list[str] = []
        tc_acc: dict[int, dict[str, str]] = {}
        usage: dict[str, Any] = {}

        async with client_ctx as client:
            async with client.stream("POST", url, content=wire_json_bytes, headers=headers) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("data:"):
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if "usage" in chunk and isinstance(chunk["usage"], dict):
                            usage = chunk["usage"]
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        if delta.get("content"):
                            piece = str(delta["content"])
                            content_parts.append(piece)
                            if on_token is not None:
                                await on_token(piece)
                        for tc_delta in delta.get("tool_calls") or []:
                            idx = int(tc_delta.get("index", 0))
                            entry = tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                            if tc_delta.get("id"):
                                entry["id"] = str(tc_delta["id"])
                            fn = tc_delta.get("function") or {}
                            if fn.get("name"):
                                entry["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                entry["arguments"] += str(fn["arguments"])

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        content = "".join(content_parts)
        parsed_calls: list[ToolCallRequest] = []
        for idx in sorted(tc_acc.keys()):
            raw = tc_acc[idx]
            raw_args = raw["arguments"]
            parse_err: str | None = None
            args_dict: dict[str, Any] = {}
            try:
                loaded = json.loads(raw_args) if raw_args else {}
                if not isinstance(loaded, dict):
                    parse_err = f"Expected JSON object, got {type(loaded).__name__}"
                else:
                    args_dict = loaded
            except json.JSONDecodeError as exc:
                parse_err = str(exc)
            parsed_calls.append(
                ToolCallRequest(
                    id=raw["id"] or f"call_{idx}",
                    name=raw["name"],
                    arguments=args_dict,
                    raw_arguments=raw_args,
                    parse_error=parse_err,
                )
            )

        prompt_tok = int(usage.get("prompt_tokens") or estimate_tokens(canonical_prefix_bytes.decode("utf-8", errors="ignore")))
        comp_tok = int(usage.get("completion_tokens") or max(1, estimate_tokens(content + json.dumps([c.model_dump() for c in parsed_calls]))))
        total_tok = int(usage.get("total_tokens") or (prompt_tok + comp_tok))
        cached_tok = int(
            usage.get("prompt_cache_hit_tokens")
            or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            or 0
        )

        preset_meta = PROVIDER_PRESETS.get(provider.preset, {})
        in_cost = float(preset_meta.get("input_cost_per_1m", "0.0"))
        out_cost = float(preset_meta.get("output_cost_per_1m", "0.0"))
        est_cost = round((prompt_tok / 1_000_000.0) * in_cost + (comp_tok / 1_000_000.0) * out_cost, 6)

        return LlmChatResult(
            content=content,
            tool_calls=parsed_calls,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            total_tokens=total_tok,
            provider_cached_tokens=cached_tok,
            estimated_cost_usd=est_cost,
            latency_ms=elapsed_ms,
            wire_payload_bytes=canonical_prefix_bytes,
            mode_badge=mode_badge,
        )
