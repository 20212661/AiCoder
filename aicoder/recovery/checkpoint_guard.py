"""Checkpoint recovery guard — an operation is never executed twice.

Scans the persisted events of ONE run and keeps every tool call that has a
result.  On resume, ``execute_tool_node`` asks the guard before executing:
a call whose id is in it is skipped and its recorded observation is restored
instead of running it again.

The identity of an operation is its ``tool_call_id`` — nothing else (W5).
Before W5 a call without an id was keyed by a hash of its name and arguments,
which cannot tell the second legitimate ``read_file a.py`` of a session from
the first; such events are simply not identified.  CoT ids used to be
``tc_0`` in every round; they now carry the iteration.

The guard is built from the events of the run in question only
(``from_events(events, run_id=…)``): two runs of one session never see each
other's operations.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..events.types import AgentEventRecord

RESULT_KINDS = ("tool_result", "tool_error")


@dataclass
class CompletedTool:
    """Record of a completed tool invocation with its observation."""

    key: str
    tool_name: str
    tool_call_id: str = ""
    observation: dict[str, Any] = field(default_factory=dict)


def _tool_key(tool_name: str, params: dict, tool_call_id: str = "") -> str:
    """The key of a tool invocation: its id.  Empty when there is none — an
    operation that cannot be named cannot be claimed as done."""
    return f"tc:{tool_call_id}" if tool_call_id else ""


def _run_id_of(event: AgentEventRecord) -> str:
    return str(getattr(event, "run_id", "") or "")


def _field(event: AgentEventRecord, name: str) -> Any:
    return getattr(event, name, None) if not isinstance(event, dict) else event.get(name)


class CheckpointGuard:
    """Tracks completed tool invocations to prevent re-execution on resume.

    Built from persisted events via ``from_events()``. Consulted by
    ``execute_tool_node`` to decide whether to skip a tool call.
    """

    def __init__(self) -> None:
        self._completed: dict[str, CompletedTool] = {}

    def is_completed(self, tool_name: str, params: dict, tool_call_id: str = "") -> bool:
        key = _tool_key(tool_name, params, tool_call_id)
        return bool(key) and key in self._completed

    def get_observation(self, tool_name: str, params: dict, tool_call_id: str = "") -> dict[str, Any] | None:
        key = _tool_key(tool_name, params, tool_call_id)
        ct = self._completed.get(key) if key else None
        return ct.observation if ct else None

    def mark_completed(
        self,
        tool_name: str,
        params: dict,
        tool_call_id: str = "",
        observation: dict[str, Any] | None = None,
    ) -> None:
        key = _tool_key(tool_name, params, tool_call_id)
        if not key:
            return  # no id, no identity: nothing is claimed
        self._completed[key] = CompletedTool(
            key=key,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            observation=dict(observation or {}),
        )

    @property
    def completed_count(self) -> int:
        return len(self._completed)

    @classmethod
    def from_events(cls, events: list[AgentEventRecord], run_id: str = "") -> CheckpointGuard:
        """Build a guard from persisted events.

        Every call that carries a ``tool_call_id`` and a result
        (``tool_result`` / ``tool_error``) with the same id is completed.
        With *run_id*, only that run's events count.
        """
        guard = cls()
        for ev in events:
            if run_id and _run_id_of(ev) != run_id:
                continue
            if _field(ev, "kind") not in RESULT_KINDS:
                continue
            payload = _field(ev, "payload") or {}
            op_id = str(payload.get("tool_call_id") or "")
            if not op_id:
                continue
            meta = payload.get("tool_meta", {})
            observation = {
                "tool_name": meta.get("tool_name", payload.get("tool_name", "")),
                "success": meta.get("success", _field(ev, "kind") == "tool_result"),
                "output": payload.get("observation", ""),
                "error": payload.get("error", ""),
                "rejected": meta.get("rejected", False),
                "tool_call_id": op_id,
                "params": {},
                **meta,
            }
            guard.mark_completed(
                tool_name=observation["tool_name"],
                params={},
                tool_call_id=op_id,
                observation=observation,
            )
        return guard


# Module-level guard registry (mirrors coder registry pattern)
_guard_registry: dict[str, CheckpointGuard] = {}


def register_guard(session_id: str, guard: CheckpointGuard) -> None:
    _guard_registry[session_id] = guard


def get_guard(session_id: str) -> CheckpointGuard | None:
    return _guard_registry.get(session_id)


def unregister_guard(session_id: str) -> None:
    _guard_registry.pop(session_id, None)
