"""Event types for the lightweight EventLog-Lite layer."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

EventKind = Literal[
    "user_message",
    "assistant_text",
    "assistant_thought",
    "model_call",
    "tool_call",
    "tool_result",
    "tool_error",
    "step_started",
    "step_finished",
    "summary_inserted",
    "compaction_applied",
    "verification_started",
    "verification_result",
    "verification_finished",
    "recovery_decision",
    "recovery_action_applied",
    "recovery_routed",
    "checkpoint_skip",
    "verification_suppressed",
    "federation_started",
    "federation_session_linked",
    "federation_restored",
    "federation_skipped",
    # W2 / H05: one terminal record per run; run_started opens it
    "run_started",
    "run_finished",
    # W3 / H09: a project's test suite run BEFORE the first write of a run —
    # what later failures are compared with; never evidence about the change
    "baseline_result",
    # W4 / H10: the budget as it is spent, the stall notice, and what the
    # budget refused (a tool call that was not executed is not a tool result)
    "budget_updated",
    "budget_exhausted",
    "stall_warning",
    "tool_skipped",
    # W5 / H14: an action with a side effect, written before it runs (with
    # the digest of what it is about to write), and the progress record that
    # names the last event it covers — what a recovery reads after a crash.
    # ``tool_call`` / ``tool_result`` carry ``tool_call_id`` since W5: it is
    # the identity of an operation.
    "op_started",
    "run_checkpoint",
]

#: Events a recovery depends on: they are flushed and fsynced before the next
#: step may happen (W5 / H14).  ``tool_result`` / ``tool_error`` are the end
#: of an operation; ``run_started`` / ``run_finished`` say whether a run is open.
DURABLE_KINDS = frozenset({
    "run_started", "run_finished", "op_started", "tool_result", "tool_error", "run_checkpoint",
})


@dataclass
class AgentEventRecord:
    """A single structured event in the agent execution log.

    Payload must be structured dict data (not a single big string).

    ``run_id`` (W2) names the attempt an event belongs to.  Events written
    before W2 have none — the field defaults to "" and is simply omitted
    when serializing them, so old readers and old files keep working.

    ``seq`` (W4) is the event's number within its store, counted from 1 in
    the order appended.  Together with ``run_id`` it identifies an event for
    a consumer that may see it twice (a replayed or duplicated
    notification): same ``(run_id, seq)`` — same event.  -1 when unknown
    (records built by hand, events written before W4).
    """

    event_id: str
    session_id: str
    iteration: int
    kind: EventKind
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    run_id: str = ""
    seq: int = -1
