"""Structured plan state — PlanStep lifecycle shared by backend and TUI.

Replaces "the model dumps a markdown plan" with a runtime state the TUI
can render as a live checklist. The model drives it through the
``update_plan`` tool (full-list replacement semantics, like mainstream
todo tools): each call replaces the whole step list, keeping the protocol
idempotent and the rendering trivial.

Step ids are index-stable within one update (plan-1, plan-2, ...); the
TUI keys by id, so a status flip re-renders one line instead of reshuffling.
"""
from __future__ import annotations

from dataclasses import dataclass

PLAN_STATUSES = ("pending", "running", "completed", "failed")

_STATUS_MARKS = {
    "pending": "[ ]",
    "running": "[~]",
    "completed": "[x]",
    "failed": "[!]",
}


@dataclass
class PlanStep:
    id: str
    description: str
    status: str = "pending"

    def to_dict(self) -> dict:
        return {"id": self.id, "description": self.description, "status": self.status}


def normalize_status(raw: str) -> str:
    lowered = (raw or "").strip().lower()
    if lowered in ("done", "complete", "completed", "ok"):
        return "completed"
    if lowered in ("run", "running", "in_progress", "active"):
        return "running"
    if lowered in ("fail", "failed", "error", "blocked"):
        return "failed"
    return "pending"


def parse_plan_steps(raw) -> list[PlanStep]:
    """Parse the update_plan payload into PlanStep list.

    Accepts a JSON list of {description, status?} objects (or already-typed
    dicts). Raises ValueError with a user-facing message on bad input.
    """
    if isinstance(raw, str):
        raw = raw.strip()
        try:
            import json
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"steps must be a JSON array — parse error: {exc}") from exc
    if not isinstance(raw, list):
        raise ValueError("steps must be a JSON array of {description, status} objects")
    if not raw:
        raise ValueError("steps must not be empty (send at least one step)")

    steps: list[PlanStep] = []
    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict) or not str(item.get("description", "")).strip():
            raise ValueError(f"step {i}: missing 'description'")
        steps.append(PlanStep(
            id=f"plan-{i}",
            description=str(item["description"]).strip()[:200],
            status=normalize_status(str(item.get("status", "pending"))),
        ))
    return steps


def render_checklist(steps: list[PlanStep]) -> str:
    lines = []
    for step in steps:
        lines.append(f"{_STATUS_MARKS.get(step.status, '[ ]')} {step.description}")
    done = sum(1 for s in steps if s.status == "completed")
    lines.append(f"({done}/{len(steps)} completed)")
    return "\n".join(lines)
