"""Four industrial context compaction strategies with prefix preservation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from liveharness.context.kv_xray import estimate_json_tokens


@dataclass
class CompactionState:
    """Persistent state across steps for epoch-frozen prefix_stable compaction."""

    frozen_epochs: list[str] = field(default_factory=list)
    frozen_until_index: int = 0
    compaction_count: int = 0
    extra_notes: dict[str, Any] = field(default_factory=dict)


def _strip_private(msg: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in msg.items() if not k.startswith("_")}


def _split_turns(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    system_msgs = [m for m in messages if m.get("role") == "system"]
    conv_msgs = [m for m in messages if m.get("role") != "system"]
    return system_msgs, conv_msgs


def _find_safe_tail_start(conv_msgs: list[dict[str, Any]], target_tail_len: int) -> int:
    """Ensure tail slice never begins on an orphan 'tool' response without its 'assistant' call."""
    if len(conv_msgs) <= target_tail_len:
        return 0
    idx = max(0, len(conv_msgs) - target_tail_len)
    # Move backwards until we are not starting on a tool message
    while idx > 0 and conv_msgs[idx].get("role") == "tool":
        idx -= 1
    return idx


def _summarize_messages_compact(messages: list[dict[str, Any]]) -> str:
    """Deterministic lossless-fact digest of archived conversation messages."""
    facts: list[str] = []
    for idx, msg in enumerate(messages):
        role = msg.get("role", "unknown")
        content = str(msg.get("content") or "").strip()
        if role == "user":
            facts.append(f"U{idx}: {content[:140]}")
        elif role == "assistant":
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                names = [tc.get("function", {}).get("name", "?") for tc in tool_calls]
                facts.append(f"A{idx}: called {','.join(names)}")
            elif content:
                facts.append(f"A{idx}: {content[:140]}")
        elif role == "tool":
            name = msg.get("name", "tool")
            snippet = content.replace("\n", " ")[:120]
            facts.append(f"T{idx}[{name}]: {snippet}")
    return " | ".join(facts[-16:])


def _build_working_memory_payload(
    archived_msgs: list[dict[str, Any]],
    recent_msgs: list[dict[str, Any]],
    user_goal: str,
) -> str:
    """Construct compact structured working memory from trajectory history."""
    executed_tools: list[str] = []
    key_observations: list[str] = []
    for msg in archived_msgs + recent_msgs:
        role = msg.get("role")
        if role == "assistant":
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {}).get("name", "")
                if fn:
                    executed_tools.append(fn)
        elif role == "tool":
            tname = msg.get("name", "tool")
            raw = str(msg.get("content") or "").replace("\n", " ").strip()
            key_observations.append(f"{tname}=>{raw[:95]}")

    wm = {
        "goal": user_goal[:220],
        "executed_tools": executed_tools[-12:],
        "key_observations": key_observations[-8:],
    }
    return "[WORKING_MEMORY] " + json.dumps(wm, ensure_ascii=False, separators=(",", ":"))


def compact_messages(
    raw_messages: list[dict[str, Any]],
    policy: str,
    keep_recent_turns: int,
    trigger_ratio: float,
    context_window_tokens: int,
    prefix_pinning: bool,
    tools_tokens: int = 0,
    step: int = 1,
    state: CompactionState | None = None,
) -> tuple[list[dict[str, Any]], bool, int, CompactionState]:
    """
    Apply selected compaction policy to raw_messages.

    Returns:
      (compacted_wire_messages, compaction_triggered, removed_count, updated_state)
    """
    if state is None:
        state = CompactionState()

    system_msgs, conv_msgs = _split_turns(raw_messages)

    # Apply prefix_pinning rule:
    # When prefix_pinning=False, inject volatile step/nonce metadata into system prompt,
    # mirroring anti-pattern that busts KV prefix cache on every turn.
    processed_system: list[dict[str, Any]] = []
    for i, sm in enumerate(system_msgs):
        copy_sm = dict(sm)
        if i == 0 and not prefix_pinning:
            copy_sm["content"] = f"[runtime_step={step};pinning=off]\n{copy_sm.get('content', '')}"
        processed_system.append(copy_sm)

    raw_est = (
        sum(estimate_json_tokens(_strip_private(m)) for m in processed_system + conv_msgs)
        + tools_tokens
    )
    trigger_tokens = int(context_window_tokens * trigger_ratio)
    target_tail_msgs = max(2, keep_recent_turns * 2)

    if policy == "raw_full":
        return [_strip_private(m) for m in (processed_system + conv_msgs)], False, 0, state

    if policy == "sliding_window":
        # Evict oldest turns whenever turn window OR token threshold is exceeded.
        # Note: evicting from head shifts message offsets and breaks KV prefix after system+tools.
        if len(conv_msgs) > target_tail_msgs or (raw_est > trigger_tokens and len(conv_msgs) > 2):
            tail_start = _find_safe_tail_start(conv_msgs, target_tail_msgs)
            if tail_start == 0 and raw_est > trigger_tokens and len(conv_msgs) > 2:
                tail_start = _find_safe_tail_start(conv_msgs, max(2, len(conv_msgs) - 2))
            if tail_start > 0:
                kept = conv_msgs[tail_start:]
                removed = tail_start
                state.compaction_count += 1
                return (
                    [_strip_private(m) for m in (processed_system + kept)],
                    True,
                    removed,
                    state,
                )
        return [_strip_private(m) for m in (processed_system + conv_msgs)], False, 0, state

    if policy == "prefix_stable":
        # Immutable multi-epoch append-only prefix compaction:
        # 1. Previously frozen epoch summaries sit right after system messages and NEVER mutate.
        # 2. Active turns after frozen_until_index grow append-only (preserving full byte LCP).
        # 3. Only when active_slice pushes est_now past trigger_tokens AND leaves at least 2 messages
        #    to archive do we freeze a NEW immutable epoch summary.
        active_slice = conv_msgs[state.frozen_until_index :]
        current_msgs: list[dict[str, Any]] = list(processed_system)
        for ep_idx, ep_text in enumerate(state.frozen_epochs, start=1):
            current_msgs.append(
                {
                    "role": "assistant",
                    "content": f"[FROZEN_CHECKPOINT_EPOCH_{ep_idx}] {ep_text}",
                }
            )
        current_msgs.extend(active_slice)

        est_now = sum(estimate_json_tokens(_strip_private(m)) for m in current_msgs) + tools_tokens
        keep_after_freeze = max(2, min(target_tail_msgs, 4))
        if est_now > trigger_tokens and len(active_slice) > keep_after_freeze:
            tail_start_rel = _find_safe_tail_start(active_slice, keep_after_freeze)
            if tail_start_rel > 0:
                newly_archived = active_slice[:tail_start_rel]
                epoch_digest = _summarize_messages_compact(newly_archived)
                state.frozen_epochs.append(epoch_digest)
                state.frozen_until_index = state.frozen_until_index + tail_start_rel
                state.compaction_count += 1
                rebuilt: list[dict[str, Any]] = list(processed_system)
                for ep_idx, ep_text in enumerate(state.frozen_epochs, start=1):
                    rebuilt.append(
                        {
                            "role": "assistant",
                            "content": f"[FROZEN_CHECKPOINT_EPOCH_{ep_idx}] {ep_text}",
                        }
                    )
                rebuilt.extend(conv_msgs[state.frozen_until_index :])
                return (
                    [_strip_private(m) for m in rebuilt],
                    True,
                    state.frozen_until_index,
                    state,
                )

        return (
            [_strip_private(m) for m in current_msgs],
            False,
            state.frozen_until_index,
            state,
        )

    if policy == "structured_working_memory":
        # Extracts structured working memory and shrinks older verbose tool outputs aggressively.
        user_goal = ""
        for m in conv_msgs:
            if m.get("role") == "user":
                user_goal = str(m.get("content") or "")
                break

        tail_start = _find_safe_tail_start(conv_msgs, min(len(conv_msgs), max(2, keep_recent_turns)))
        if len(conv_msgs) > 3 and (raw_est > trigger_tokens or tail_start > 0):
            archived = conv_msgs[:tail_start]
            recent = []
            # Truncate bulky tool outputs inside recent messages except the very latest one
            for idx, m in enumerate(conv_msgs[tail_start:]):
                cm = dict(m)
                if cm.get("role") == "tool" and idx < len(conv_msgs[tail_start:]) - 1:
                    c = str(cm.get("content") or "")
                    if len(c) > 180:
                        cm["content"] = c[:160] + "...[truncated_into_working_memory]"
                recent.append(cm)

            wm_text = _build_working_memory_payload(archived, recent, user_goal)
            wm_msg = {
                "role": "system",
                "content": wm_text,
                "_liveharness_segment": "working_memory",
            }
            out_msgs = [_strip_private(m) for m in (processed_system + [wm_msg] + recent)]
            state.compaction_count += 1
            return out_msgs, True, len(archived), state

        return [_strip_private(m) for m in (processed_system + conv_msgs)], False, 0, state

    raise ValueError(f"Unknown compaction policy: {policy}")
