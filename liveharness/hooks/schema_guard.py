"""Strict JSON Schema validation and self-heal feedback generator."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from liveharness.hooks.chain import HookDecision
from liveharness.models import ToolCallRequest, ToolDefinition


def validate_tool_arguments(
    tool_call: ToolCallRequest,
    tool_def: ToolDefinition | None,
    strict_schema_heal: bool,
) -> tuple[bool, dict[str, Any] | None, HookDecision | None]:
    """
    Validate tool arguments against JSON Schema.

    Returns:
      (is_valid, error_payload_if_invalid, hook_decision)
    """
    if tool_call.parse_error:
        err_payload = {
            "error": "SchemaValidationError",
            "tool": tool_call.name,
            "reason": f"Malformed JSON arguments: {tool_call.parse_error}",
            "raw_arguments": tool_call.raw_arguments[:300],
            "expected_schema": tool_def.parameters if tool_def else {},
            "self_heal_hint": "Emit a valid JSON object matching expected_schema on the next turn.",
        }
        decision = HookDecision(
            hook_name="schema_guard",
            phase="pre",
            action="heal" if strict_schema_heal else "block",
            reason=f"Malformed JSON arguments for {tool_call.name}",
            detail=err_payload,
        )
        return False, err_payload, decision

    if tool_def is None:
        err_payload = {
            "error": "UnknownToolError",
            "tool": tool_call.name,
            "reason": f"Tool '{tool_call.name}' does not exist in active catalog.",
        }
        decision = HookDecision(
            hook_name="schema_guard",
            phase="pre",
            action="block",
            reason=f"Unknown tool: {tool_call.name}",
            detail=err_payload,
        )
        return False, err_payload, decision

    if not strict_schema_heal:
        return True, None, None

    validator = Draft202012Validator(tool_def.parameters)
    errors = sorted(validator.iter_errors(tool_call.arguments), key=lambda e: list(e.path))
    if not errors:
        return True, None, HookDecision(
            hook_name="schema_guard",
            phase="pre",
            action="allow",
            reason=f"Arguments validated against JSON Schema for {tool_call.name}",
        )

    violations = [
        {
            "path": ".".join(str(p) for p in err.path) or "$",
            "message": err.message,
            "validator": err.validator,
        }
        for err in errors
    ]
    err_payload = {
        "error": "SchemaValidationError",
        "tool": tool_call.name,
        "violations": violations,
        "received_arguments": tool_call.arguments,
        "expected_schema": tool_def.parameters,
        "self_heal_hint": "Fix the schema violations above and retry the tool call.",
    }
    decision = HookDecision(
        hook_name="schema_guard",
        phase="pre",
        action="heal",
        reason=f"Schema validation failed for {tool_call.name}: {violations[0]['message']}",
        detail=err_payload,
    )
    return False, err_payload, decision
