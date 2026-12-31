"""Async Human-in-the-Loop (HITL) approval gate with live JSON argument editing."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

from liveharness.models import HitlDecisionRequest, HitlPendingRequest, utc_now_iso


@dataclass
class HitlResolution:
    approved: bool
    arguments: dict[str, Any]
    edited: bool = False
    reason: str = ""


@dataclass
class _PendingEntry:
    request: HitlPendingRequest
    event: asyncio.Event
    resolution: HitlResolution | None = None


class HitlCoordinator:
    """Manages async pause/edit/approve/reject gates for live agent runs."""

    def __init__(self) -> None:
        self._pending: dict[str, dict[str, _PendingEntry]] = {}

    async def await_approval(
        self,
        run_id: str,
        step: int,
        seq: int,
        tool_name: str,
        arguments: dict[str, Any],
        tool_schema: dict[str, Any],
        risk_reason: str,
        on_wait: Any = None,
        timeout_sec: float = 300.0,
    ) -> HitlResolution:
        approval_id = f"hitl_{uuid.uuid4().hex[:10]}"
        req = HitlPendingRequest(
            approval_id=approval_id,
            run_id=run_id,
            step=step,
            seq=seq,
            tool_name=tool_name,
            arguments=arguments,
            tool_schema=tool_schema,
            risk_reason=risk_reason,
            created_at=utc_now_iso(),
        )
        entry = _PendingEntry(request=req, event=asyncio.Event())
        self._pending.setdefault(run_id, {})[approval_id] = entry

        if on_wait is not None:
            await on_wait(req)

        try:
            await asyncio.wait_for(entry.event.wait(), timeout=timeout_sec)
        except TimeoutError:
            entry.resolution = HitlResolution(
                approved=False,
                arguments=arguments,
                reason=f"HITL approval timed out after {timeout_sec}s",
            )
        finally:
            run_map = self._pending.get(run_id)
            if run_map:
                run_map.pop(approval_id, None)
                if not run_map:
                    self._pending.pop(run_id, None)

        assert entry.resolution is not None
        return entry.resolution

    def resolve(
        self,
        run_id: str,
        approval_id: str,
        decision: HitlDecisionRequest,
    ) -> HitlPendingRequest | None:
        run_map = self._pending.get(run_id)
        if not run_map or approval_id not in run_map:
            return None
        entry = run_map[approval_id]
        if decision.action == "approve":
            edited = decision.edited_arguments is not None
            final_args = (
                decision.edited_arguments
                if decision.edited_arguments is not None
                else entry.request.arguments
            )
            entry.resolution = HitlResolution(
                approved=True,
                arguments=final_args,
                edited=edited,
                reason=decision.reason or ("Approved with edited arguments" if edited else "Approved"),
            )
        else:
            entry.resolution = HitlResolution(
                approved=False,
                arguments=entry.request.arguments,
                edited=False,
                reason=decision.reason or "Rejected by human operator",
            )
        entry.event.set()
        return entry.request

    def list_pending(self, run_id: str | None = None) -> list[HitlPendingRequest]:
        if run_id is not None:
            return [e.request for e in self._pending.get(run_id, {}).values()]
        out: list[HitlPendingRequest] = []
        for entries in self._pending.values():
            out.extend(e.request for e in entries.values())
        return out

    def cancel_run(self, run_id: str, reason: str = "Run cancelled") -> None:
        entries = list(self._pending.get(run_id, {}).values())
        for entry in entries:
            if entry.resolution is None:
                entry.resolution = HitlResolution(
                    approved=False,
                    arguments=entry.request.arguments,
                    reason=reason,
                )
            entry.event.set()
