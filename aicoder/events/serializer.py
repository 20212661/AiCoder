"""Event serialization — stable dict conversion for persistence.

Round-trip: event_to_dict(event) -> dict -> event_from_dict(dict) -> event
All fields preserved: event_id, session_id, iteration, kind, payload, created_at,
and run_id when the event has one (W2).  Events written before W2 carry no
``run_id`` key; they deserialize with ``run_id == ""``.
"""
from __future__ import annotations

from aicoder.events.types import AgentEventRecord, EventKind


def event_to_dict(event: AgentEventRecord) -> dict:
    """Convert an AgentEventRecord to a JSON-serializable dict."""
    d = {
        "event_id": event.event_id,
        "session_id": event.session_id,
        "iteration": event.iteration,
        "kind": event.kind,
        "payload": event.payload,
        "created_at": event.created_at,
    }
    run_id = getattr(event, "run_id", "")
    if run_id:
        d["run_id"] = run_id
    seq = getattr(event, "seq", -1)
    if seq is not None and seq >= 0:
        d["seq"] = seq
    return d


def event_from_dict(data: dict) -> AgentEventRecord:
    """Reconstruct an AgentEventRecord from a dict.

    Raises KeyError if required fields are missing.
    """
    return AgentEventRecord(
        event_id=data["event_id"],
        session_id=data["session_id"],
        iteration=data["iteration"],
        kind=data["kind"],
        payload=data.get("payload", {}),
        created_at=data.get("created_at", 0.0),
        run_id=data.get("run_id", "") or "",
        seq=int(data.get("seq", -1)),
    )
