"""Composable Pre/Post hook chain abstractions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class HookDecision:
    hook_name: str
    phase: str  # "pre" | "post"
    action: str  # "allow" | "warn" | "block" | "heal" | "edit"
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class HookState:
    taint_active: bool = False
    taint_sources: list[str] = field(default_factory=list)
    decisions: list[HookDecision] = field(default_factory=list)


@dataclass
class PreHookResult:
    allowed: bool
    arguments: dict[str, Any]
    blocked_payload: dict[str, Any] | None = None
    decisions: list[HookDecision] = field(default_factory=list)


@dataclass
class PostHookResult:
    output: dict[str, Any]
    decisions: list[HookDecision] = field(default_factory=list)
