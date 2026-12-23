"""Run progress — the run as a TUI can show it (W4 / H12).

:class:`RunProgress` is fed the events of one run, in the order they were
appended, and turns each into at most one JSON-RPC notification:

    run_started               -> run/started
    step_started, model_call,
    tool_call, tool_result,
    tool_error, tool_skipped,
    verification_started,
    verification_finished, …  -> run/progress   (current step, counters,
    recovery_*,                                   changed files, checks, usage,
    budget_exhausted,                             budget)
    stall_warning,
    compaction_applied
    verification_result       -> verification/result
    run_finished               -> run/finished   (the RunResult)

Every notification carries ``run_id`` and ``seq`` — the event's number in
its store.  That is what a consumer deduplicates on: the same
``(run_id, seq)`` seen again is a replay, and an event whose ``run_id`` is
not the current run's is a late arrival from an earlier run.  ``idle`` in
``status/update`` only means the backend is not busy; how a run ended is
in ``run/finished`` and nowhere else.

Counters come from the events themselves, each counted once per
``event_id``: a replayed log does not double them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .result import Usage

__all__ = ["RunProgress", "RUN_NOTIFICATIONS"]

#: The notifications this module produces.
RUN_NOTIFICATIONS = ("run/started", "run/progress", "verification/result", "run/finished")

#: Events that move the "current step" and are worth a progress notification.
#: ``budget_updated`` is not among them: it fires with every reservation, so
#: its snapshot rides along with the next notification instead.
_PROGRESS_KINDS: dict[str, str] = {
    "step_started": "thinking",
    "model_call": "model",
    "tool_call": "tool",
    "tool_result": "tool",
    "tool_error": "tool",
    "tool_skipped": "tool",
    "checkpoint_skip": "tool",
    "verification_started": "verifying",
    "verification_finished": "verifying",
    "verification_suppressed": "verifying",
    "baseline_result": "verifying",
    "recovery_decision": "recovery",
    "recovery_action_applied": "recovery",
    "recovery_routed": "recovery",
    "budget_exhausted": "budget",
    "stall_warning": "budget",
    "compaction_applied": "context",
    # W5 / H14: an operation with a side effect was put on the record and is
    # about to run (``run_checkpoint`` is bookkeeping: no notification)
    "op_started": "tool",
}

_MAX_CHECKS = 30
_MAX_TEXT = 300


def _clip(text: Any, limit: int = _MAX_TEXT) -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def check_view(payload: dict) -> dict[str, Any]:
    """One verification result, bounded: the TUI needs the verdict and the
    failures, not the whole log."""
    view = {
        "task_id": payload.get("task_id", ""),
        "status": payload.get("status", ""),
        "required": bool(payload.get("required", True)),
        "exit_code": payload.get("exit_code"),
        "reason": _clip(payload.get("reason", "")),
        "error_message": _clip(payload.get("error_message", "")),
        "files": dict(payload.get("files") or {}),
        "project": payload.get("project", ""),
        "duration_ms": payload.get("duration_ms"),
        "reused": bool(payload.get("reused", False)),
    }
    failures = payload.get("failures") or []
    if failures:
        view["failures"] = [{
            "test": _clip(f.get("test", "")),
            "kind": f.get("kind", ""),
            "message": _clip(f.get("message", "")),
            "location": _clip(f.get("location", "")),
        } for f in failures[:20]]
    preview = payload.get("output_preview") or ""
    if preview:
        view["output_preview"] = _clip(preview, 400)
    return view


def budget_view(snapshot: dict | None) -> dict[str, Any]:
    """The ``budget`` section of a notification: limits, use, what stopped."""
    if not snapshot:
        return {}
    view: dict[str, Any] = {}
    if snapshot.get("limits"):
        view["limits"] = dict(snapshot["limits"])
    for key in ("max_model_calls", "max_tool_calls", "max_repairs", "max_seconds",
                "max_stall_repeats", "stall_warn_at"):
        if key in snapshot and "limits" not in view:
            view.setdefault("limits", {})[key] = snapshot[key]
    for key in ("used", "remaining", "stopped", "stall"):
        if snapshot.get(key) not in (None, {}):
            view[key] = snapshot[key]
    return view


@dataclass
class RunProgress:
    """Accumulates the events of one run into progress notifications."""

    session_id: str = ""
    turn_id: str = ""
    run_id: str = ""
    step: str = ""
    iteration: int = 0
    detail: str = ""
    finished: bool = False
    result: dict = field(default_factory=dict)
    _seen: set = field(default_factory=set)
    _model_calls: list = field(default_factory=list)
    tool_calls: int = 0
    changed: dict = field(default_factory=dict)  # path -> created | modified | deleted
    checks: dict = field(default_factory=dict)  # task_id -> latest check_view
    budget: dict = field(default_factory=dict)

    def feed(self, event: dict) -> dict[str, Any] | None:
        """The notification for *event* (``event_to_dict`` form), or None."""
        event_id = event.get("event_id")
        if event_id:
            if event_id in self._seen:
                return None  # a replay: already counted, already shown
            self._seen.add(event_id)
        kind = event.get("kind", "")
        payload = event.get("payload") or {}
        run_id = event.get("run_id") or self.run_id
        envelope = {
            "run_id": run_id,
            "seq": int(event.get("seq", -1)),
            "session_id": event.get("session_id", self.session_id),
            "turn_id": self.turn_id,
        }
        self.iteration = int(event.get("iteration", self.iteration))

        if kind == "run_started":
            self.run_id = run_id
            self.step, self.detail = "thinking", ""
            self.budget = budget_view({"limits": payload.get("budget")})
            return {"method": "run/started", "params": {**payload, **envelope}}

        if kind == "run_finished":
            self.finished = True
            self.result = dict(payload)
            self.step = "finished"
            return {"method": "run/finished", "params": {**envelope, "result": payload}}

        if kind == "verification_result":
            self.checks[str(payload.get("task_id", ""))] = check_view(payload)
            if len(self.checks) > _MAX_CHECKS:
                self.checks.pop(next(iter(self.checks)))
            self.step, self.detail = "verifying", (
                f"{payload.get('task_id', 'check')} {payload.get('status', '')}".strip()
            )
            return {"method": "verification/result", "params": {**envelope, "check": check_view(payload)}}

        if kind == "budget_updated":
            self.budget = budget_view(payload)
            return None

        step = _PROGRESS_KINDS.get(kind)
        if step is None:
            return None
        self.step = step
        self._absorb(kind, payload)
        return self.progress(envelope)

    # -- counters ------------------------------------------------------------
    def _absorb(self, kind: str, payload: dict) -> None:
        meta = payload.get("tool_meta") or {}
        if kind == "model_call":
            self._model_calls.append({"kind": "model_call", "payload": payload})
            tokens = payload.get("input_tokens")
            if payload.get("outcome") == "error" or tokens is None:
                self.detail = f"call failed ({payload.get('attempts', 1)} request(s), usage unknown)"
            else:
                self.detail = f"call: in {tokens} / out {payload.get('output_tokens', 0)} tokens"
        elif kind == "tool_call":
            name = payload.get("tool_name", "")
            args = payload.get("tool_input") or {}
            first = next(iter(args.values()), "") if isinstance(args, dict) else ""
            self.detail = f"{name} {first}".strip() + " …"
        elif kind in ("tool_result", "tool_error"):
            self.tool_calls += 1
            name = meta.get("tool_name", "") or payload.get("tool_name", "")
            ok = meta.get("success", kind == "tool_result")
            self.detail = f"{name} {'✓' if ok else '✗'} {_clip(meta.get('summary', ''), 120)}".strip()
            for effect in meta.get("effects") or []:
                if effect.get("path") and effect.get("action") in ("created", "modified", "deleted"):
                    self.changed[effect["path"]] = effect["action"]
        elif kind == "tool_skipped":
            self.detail = f"{payload.get('tool_name', '')} not executed: {_clip(payload.get('reason', ''), 160)}"
        elif kind == "checkpoint_skip":
            self.detail = f"{payload.get('tool_name', '')}: already done before the interruption"
        elif kind == "op_started":
            targets = payload.get("targets") or []
            what = ", ".join(t.get("path", "") for t in targets if isinstance(t, dict)) or "shell command"
            self.detail = f"{payload.get('tool', '')} {what}: recorded before it runs"
        elif kind == "verification_started":
            tasks = payload.get("tasks") or []
            self.detail = f"{payload.get('task_count', len(tasks))} check(s) started"
        elif kind == "verification_finished":
            self.detail = (f"{payload.get('pass_count', 0)} passed, {payload.get('fail_count', 0)} failed"
                           f"{', ' + str(payload.get('error_count')) + ' not run' if payload.get('error_count') else ''}")
        elif kind == "verification_suppressed":
            self.detail = f"{payload.get('task_id', '')}: {_clip(payload.get('reason', ''), 120)}"
        elif kind == "baseline_result":
            self.detail = f"baseline {payload.get('task_id', '')}: {payload.get('status', '')}"
        elif kind == "recovery_decision":
            self.detail = f"{payload.get('action', '')} — {_clip(payload.get('reason', ''), 120)}"
        elif kind == "recovery_routed":
            self.detail = f"{payload.get('target', '')} ({_clip(payload.get('reason', ''), 100)})"
        elif kind == "recovery_action_applied":
            self.detail = "action applied"
        elif kind in ("budget_exhausted", "stall_warning"):
            self.budget = budget_view(payload)
            if kind == "stall_warning":
                self.detail = (f"no progress: {payload.get('repeats')} identical round(s)"
                               f" — {_clip(payload.get('action', ''), 80)}")
            else:
                self.detail = f"{payload.get('dimension', '')} used up — {_clip(payload.get('detail', ''), 120)}"
        elif kind == "compaction_applied":
            self.detail = (f"compacted {payload.get('before_tokens')} → {payload.get('after_tokens')} tokens "
                           f"({payload.get('truncated', 0)} shortened, {payload.get('dropped_rounds', 0)} dropped)")
        elif kind == "step_started":
            self.detail = ""

    def progress(self, envelope: dict) -> dict[str, Any]:
        usage = Usage.from_events(self._model_calls)
        usage.tool_calls = self.tool_calls
        return {
            "method": "run/progress",
            "params": {
                **envelope,
                "step": self.step,
                "iteration": self.iteration,
                "detail": self.detail,
                "model_calls": usage.model_calls,
                "tool_calls": self.tool_calls,
                "changed_files": sorted(self.changed),
                "changes": dict(self.changed),
                "checks": list(self.checks.values()),
                "usage": usage.to_dict(),
                "budget": dict(self.budget),
            },
        }
