"""Configuration models and provider presets for LiveHarness."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "wire_testbed": {
        "label": "LOCAL WIRE TESTBED (Zero-Key)",
        "base_url": "local://wire-testbed/v1",
        "model": "liveharness-wire-v1",
        "input_cost_per_1m": "0.0",
        "output_cost_per_1m": "0.0",
    },
    "deepseek": {
        "label": "DeepSeek OpenAI-Compatible",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "input_cost_per_1m": "0.27",
        "output_cost_per_1m": "1.10",
    },
    "qwen": {
        "label": "Qwen / DashScope Compatible",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "input_cost_per_1m": "0.40",
        "output_cost_per_1m": "1.20",
    },
    "kimi": {
        "label": "Kimi / Moonshot Compatible",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "input_cost_per_1m": "1.65",
        "output_cost_per_1m": "1.65",
    },
    "openai": {
        "label": "OpenAI Compatible",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "input_cost_per_1m": "0.15",
        "output_cost_per_1m": "0.60",
    },
    "custom": {
        "label": "Custom OpenAI-Compatible Endpoint",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "custom-model",
        "input_cost_per_1m": "0.0",
        "output_cost_per_1m": "0.0",
    },
}


class ChaosConfig(BaseModel):
    enabled: bool = False
    seed: int = 42
    timeout_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    transient_error_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    malformed_json_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    injection_payload_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    base_backoff_ms: int = Field(default=40, ge=5, le=2000)


class ProviderConfig(BaseModel):
    mode: Literal["testbed", "live"] = "testbed"
    preset: Literal["wire_testbed", "deepseek", "qwen", "kimi", "openai", "custom"] = "wire_testbed"
    base_url: str = "local://wire-testbed/v1"
    model: str = "liveharness-wire-v1"
    api_key: str = ""
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)

    def redacted(self) -> ProviderConfig:
        masked = ""
        if self.api_key:
            if len(self.api_key) <= 8:
                masked = "***"
            else:
                masked = f"{self.api_key[:4]}...{self.api_key[-4:]}"
        return self.model_copy(update={"api_key": masked})

    def is_wire_testbed(self) -> bool:
        return self.mode == "testbed" or self.preset == "wire_testbed" or not self.api_key.strip()


class HarnessConfig(BaseModel):
    loop_mode: Literal["react", "plan_execute_verify"] = "react"
    max_steps: int = Field(default=12, ge=1, le=50)
    token_budget: int = Field(default=32000, ge=500, le=256000)
    cost_cap_usd: float = Field(default=1.0, ge=0.01, le=50.0)
    repeat_loop_threshold: int = Field(default=3, ge=2, le=10)

    compaction_policy: Literal[
        "raw_full",
        "sliding_window",
        "prefix_stable",
        "structured_working_memory",
    ] = "prefix_stable"
    keep_recent_turns: int = Field(default=4, ge=1, le=20)
    compaction_trigger_ratio: float = Field(default=0.65, ge=0.1, le=0.95)
    context_window_tokens: int = Field(default=8192, ge=512, le=131072)
    prefix_pinning: bool = True

    tool_routing_mode: Literal["full_dump", "dynamic_topk"] = "dynamic_topk"
    tool_top_k: int = Field(default=6, ge=1, le=64)

    injection_guard_mode: Literal["off", "warn", "block"] = "block"
    strict_schema_heal: bool = True
    hitl_mode: Literal["off", "dangerous_only", "every_step"] = "dangerous_only"

    chaos: ChaosConfig = Field(default_factory=ChaosConfig)
    provider: ProviderConfig = Field(default_factory=ProviderConfig)

    gateway_url: str = "http://127.0.0.1:8088"
    use_gateway: bool = False

    def redacted(self) -> HarnessConfig:
        return self.model_copy(update={"provider": self.provider.redacted()})

    def apply_patch(self, patch: dict[str, Any]) -> HarnessConfig:
        data = self.model_dump()
        for key, value in patch.items():
            if key == "chaos" and isinstance(value, dict):
                data["chaos"].update(value)
            elif key == "provider" and isinstance(value, dict):
                # Do not clobber existing api_key with redacted placeholder
                incoming = dict(value)
                if incoming.get("api_key", "").endswith("***") or "..." in incoming.get("api_key", ""):
                    if incoming.get("api_key") == self.provider.redacted().api_key:
                        incoming.pop("api_key", None)
                data["provider"].update(incoming)
            elif key in data:
                data[key] = value
        return HarnessConfig.model_validate(data)


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    data_dir = get_project_root() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir
