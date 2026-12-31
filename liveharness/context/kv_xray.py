"""Byte-level SHA-256 KV-Cache Prefix X-Ray & prompt token breakdown."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from liveharness.models import KvCategoryBreakdown, KvXraySnapshot


def estimate_tokens(text: str) -> int:
    """Fast deterministic CJK-aware token estimator."""
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    est = int(ascii_chars * 0.27 + non_ascii * 1.35 + 0.5)
    return max(1, est)


def estimate_json_tokens(obj: Any) -> int:
    return estimate_tokens(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def serialize_wire_payload(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.0,
) -> bytes:
    """Canonical wire serialization with static prefix fields first."""
    body: dict[str, Any] = {
        "model": model,
        "temperature": temperature,
    }
    if tools:
        body["tools"] = tools
    body["messages"] = messages
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def compute_lcp_bytes(prev_bytes: bytes | None, curr_bytes: bytes) -> int:
    """Compute exact Longest Common Prefix length in bytes."""
    if not prev_bytes:
        return 0
    limit = min(len(prev_bytes), len(curr_bytes))
    # Fast chunked scan for high-throughput comparisons
    step = 256
    i = 0
    while i + step <= limit:
        if prev_bytes[i : i + step] != curr_bytes[i : i + step]:
            break
        i += step
    while i < limit and prev_bytes[i] == curr_bytes[i]:
        i += 1
    return i


def _sha256_short(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


class KvXrayAnalyzer:
    """Stateful per-run analyzer tracking consecutive wire payloads for KV-cache hits."""

    def __init__(self) -> None:
        self._prev_bytes: bytes | None = None
        self._prev_segments: dict[str, str] = {}

    def reset(self) -> None:
        self._prev_bytes = None
        self._prev_segments = {}

    def analyze(
        self,
        step: int,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        compaction_policy: str,
        prefix_pinning: bool,
        context_window_tokens: int,
        compaction_triggered: bool = False,
        compacted_messages_removed: int = 0,
    ) -> tuple[KvXraySnapshot, bytes]:
        curr_bytes = serialize_wire_payload(
            model=model,
            messages=messages,
            tools=tools,
            temperature=temperature,
        )

        system_msgs: list[dict[str, Any]] = []
        working_memory_msgs: list[dict[str, Any]] = []
        history_msgs: list[dict[str, Any]] = []
        tool_output_msgs: list[dict[str, Any]] = []

        for msg in messages:
            role = msg.get("role", "")
            meta_tag = msg.get("_liveharness_segment")
            if meta_tag == "working_memory" or (
                role == "system" and str(msg.get("content", "")).startswith("[WORKING_MEMORY]")
            ):
                working_memory_msgs.append(msg)
            elif role == "system":
                system_msgs.append(msg)
            elif role == "tool":
                tool_output_msgs.append(msg)
            else:
                history_msgs.append(msg)

        # Clean private metadata before wire bytes (caller should already strip, ensure here too)
        clean_messages = [
            {k: v for k, v in m.items() if not k.startswith("_")} for m in messages
        ]
        if clean_messages != messages:
            curr_bytes = serialize_wire_payload(
                model=model,
                messages=clean_messages,
                tools=tools,
                temperature=temperature,
            )

        sys_tokens = sum(estimate_json_tokens({k: v for k, v in m.items() if not k.startswith("_")}) for m in system_msgs)
        tools_tokens = estimate_json_tokens(tools) if tools else 0
        wm_tokens = sum(estimate_json_tokens({k: v for k, v in m.items() if not k.startswith("_")}) for m in working_memory_msgs)
        history_tokens = sum(estimate_json_tokens({k: v for k, v in m.items() if not k.startswith("_")}) for m in history_msgs)
        tool_out_tokens = sum(estimate_json_tokens({k: v for k, v in m.items() if not k.startswith("_")}) for m in tool_output_msgs)
        total_tokens = sys_tokens + tools_tokens + wm_tokens + history_tokens + tool_out_tokens

        segment_hashes = {
            "tools": _sha256_short(json.dumps(tools or [], ensure_ascii=False, separators=(",", ":"))),
            "system": _sha256_short(json.dumps(
                [{k: v for k, v in m.items() if not k.startswith("_")} for m in system_msgs],
                ensure_ascii=False,
                separators=(",", ":"),
            )),
            "working_memory": _sha256_short(json.dumps(
                [{k: v for k, v in m.items() if not k.startswith("_")} for m in working_memory_msgs],
                ensure_ascii=False,
                separators=(",", ":"),
            )),
            "history": _sha256_short(json.dumps(
                [{k: v for k, v in m.items() if not k.startswith("_")} for m in history_msgs],
                ensure_ascii=False,
                separators=(",", ":"),
            )),
        }

        lcp_bytes = compute_lcp_bytes(self._prev_bytes, curr_bytes)
        prefix_hit_rate = round(lcp_bytes / max(1, len(curr_bytes)), 4) if self._prev_bytes else 0.0
        cached_prefix_tokens = int(round(total_tokens * prefix_hit_rate))
        uncached_tokens = max(0, total_tokens - cached_prefix_tokens)

        if self._prev_bytes is None:
            diff_reason = "first_turn"
        elif segment_hashes["tools"] != self._prev_segments.get("tools"):
            diff_reason = "tools_changed"
        elif segment_hashes["system"] != self._prev_segments.get("system"):
            diff_reason = "system_changed"
        elif segment_hashes["working_memory"] != self._prev_segments.get("working_memory"):
            diff_reason = "working_memory_updated"
        elif lcp_bytes >= max(0, len(self._prev_bytes) - 8):
            diff_reason = "append_only_prefix_hit"
        else:
            diff_reason = "history_trimmed_from_head"

        prefix_sha256 = hashlib.sha256(
            curr_bytes[:lcp_bytes] if lcp_bytes > 0 else curr_bytes[: min(256, len(curr_bytes))]
        ).hexdigest()[:16]

        breakdown = KvCategoryBreakdown(
            system=sys_tokens,
            tools=tools_tokens,
            working_memory=wm_tokens,
            history=history_tokens,
            tool_outputs=tool_out_tokens,
            total_prompt_tokens=total_tokens,
            context_window_tokens=context_window_tokens,
            utilization_pct=round(min(100.0, (total_tokens / max(1, context_window_tokens)) * 100.0), 2),
        )

        snapshot = KvXraySnapshot(
            step=step,
            compaction_policy=compaction_policy,
            prefix_pinning=prefix_pinning,
            payload_bytes=len(curr_bytes),
            lcp_bytes=lcp_bytes,
            prefix_hit_rate=prefix_hit_rate,
            cached_prefix_tokens=cached_prefix_tokens,
            uncached_tokens=uncached_tokens,
            prefix_sha256=prefix_sha256,
            segment_hashes=segment_hashes,
            first_diff_byte=lcp_bytes,
            first_diff_reason=diff_reason,
            compaction_triggered=compaction_triggered,
            compacted_messages_removed=compacted_messages_removed,
            breakdown=breakdown,
        )

        self._prev_bytes = curr_bytes
        self._prev_segments = segment_hashes
        return snapshot, curr_bytes
