"""Run budget — what ONE run may consume before it is stopped (W4 / H10).

A budget is checked BEFORE the thing that would consume it, never after:

    model call     reserved in model_node, before the runner asks the model
    tool call      reserved in execute_tool_node, before each execution
    repair round   granted by the judge only while ``max_repairs`` allows it
    time           read from an injectable clock at every safe point

So "the cap is 2" means exactly two model calls happen, whatever the model
asks for on the third; the run then ends ``budget_exhausted`` with a reason
that names the dimension that ran out — and the terminal event is written
once.

Stall detection lives here too (W4-2).  A round that repeats the previous
round's actions with identical results while the workspace version did not
change makes no progress.  The first repeat gets a notice for the model, the
``max_stall_repeats``-th stops the run; anything that changes a file version
starts the count over.

Nothing here imports the graph or the coder: the tracker is pure accounting
on a clock, which is what makes the time budget testable (``FakeClock``).
How usage is qualified (measured / estimated / unknown) is
:class:`aicoder.harness.result.Usage`.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable

__all__ = [
    "HARD_CEILINGS", "STEPS_PER_LOOP", "BudgetTracker", "FakeClock", "RunBudget",
    "monotonic", "recursion_limit_for", "stall_action", "stall_fingerprint",
]

#: Graph steps one loop iteration costs: model, parse, permission, execute,
#: verify, observe, judge.  The LangGraph recursion limit is derived from it.
STEPS_PER_LOOP = 7

#: A limit of ``None`` means "nothing was configured".  The tracker still
#: works with a number so that a run can never loop forever.
HARD_CEILINGS: dict[str, Any] = {
    "max_model_calls": 200,
    "max_tool_calls": 2000,
    "max_seconds": 4 * 3600,
}

DEFAULT_MAX_MODEL_CALLS = 12
DEFAULT_MAX_TOOL_CALLS = 60
DEFAULT_MAX_SECONDS = 900.0
DEFAULT_MAX_STALL_REPEATS = 3
DEFAULT_STALL_WARN_AT = 2


def monotonic() -> float:
    """The clock every tracker reads unless one is injected.

    Resolved at each call (never bound at construction), so a test replaces
    it with ``monkeypatch.setattr(budget, "monotonic", fake.monotonic)``.
    """
    return time.monotonic()


class FakeClock:
    """A clock that only moves when a test says so."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass(frozen=True)
class RunBudget:
    """The limits of one run.  ``None`` leaves a dimension unconfigured.

    ``max_repairs`` is the repair budget of ``CompletionPolicy`` (W3), now a
    run setting; ``max_stall_repeats`` 0 switches stall detection off.
    """

    max_model_calls: int | None = DEFAULT_MAX_MODEL_CALLS
    max_tool_calls: int | None = DEFAULT_MAX_TOOL_CALLS
    max_repairs: int = 2
    max_seconds: float | None = DEFAULT_MAX_SECONDS
    max_stall_repeats: int = DEFAULT_MAX_STALL_REPEATS
    stall_warn_at: int = DEFAULT_STALL_WARN_AT

    def __post_init__(self) -> None:
        for name in ("max_model_calls", "max_tool_calls", "max_repairs"):
            value = getattr(self, name)
            minimum = 1 if name == "max_model_calls" else 0
            if value is not None and value < minimum:
                raise ValueError(f"{name} must be at least {minimum}, got {value}")
        if self.max_seconds is not None and self.max_seconds <= 0:
            raise ValueError(f"max_seconds must be positive, got {self.max_seconds}")
        if self.max_stall_repeats < 0:
            raise ValueError("max_stall_repeats must not be negative")
        if self.max_stall_repeats == 1:
            raise ValueError("max_stall_repeats must be 0 (off) or at least 3: a notice comes before the stop")
        if self.max_stall_repeats and not 2 <= self.stall_warn_at < self.max_stall_repeats:
            raise ValueError("stall_warn_at must be the repeat that gets the notice: 2 .. max_stall_repeats - 1")

    # -- limits as numbers -----------------------------------------------------
    # Only ``None`` means "not configured".  A 0 is a 0: ``max_tool_calls=0``
    # refuses every tool call (it used to fall back to the hard ceiling).
    @property
    def model_calls_limit(self) -> int:
        return HARD_CEILINGS["max_model_calls"] if self.max_model_calls is None else self.max_model_calls

    @property
    def tool_calls_limit(self) -> int:
        return HARD_CEILINGS["max_tool_calls"] if self.max_tool_calls is None else self.max_tool_calls

    @property
    def seconds_limit(self) -> float:
        return HARD_CEILINGS["max_seconds"] if self.max_seconds is None else self.max_seconds

    def effective(self) -> dict[str, Any]:
        """The limits the tracker enforces (no ``None`` left)."""
        return {
            "max_model_calls": self.model_calls_limit,
            "max_tool_calls": self.tool_calls_limit,
            "max_repairs": self.max_repairs,
            "max_seconds": self.seconds_limit,
            "max_stall_repeats": self.max_stall_repeats,
            "stall_warn_at": self.stall_warn_at,
        }

    def to_dict(self) -> dict[str, Any]:
        """As configured (``None`` kept: "not configured" is information)."""
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict | None) -> "RunBudget":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


def recursion_limit_for(max_model_calls: int) -> int:
    """LangGraph's step limit for a model-call budget: prepare_context, every
    loop, summarize — plus one loop of slack.  Set explicitly so the graph's
    own limit can never pre-empt the budget verdict."""
    return 2 + STEPS_PER_LOOP * (max_model_calls + 1)


class BudgetTracker:
    """Live accounting for one run.

    The AgentAppRunner creates it from the run's :class:`RunBudget` and hangs
    it on the ``RunContext``; graph nodes reach it through the run registry.
    Every change is reported through ``emit(kind, payload, iteration)`` so the
    event log — and whatever subscribes to it — sees the budget as it is
    spent.
    """

    def __init__(
        self,
        budget: RunBudget | None = None,
        *,
        clock: Callable[[], float] | None = None,
        emit: Callable[[str, dict], None] | None = None,
    ) -> None:
        self.limits = budget or RunBudget()
        self._clock = clock
        self._emit = emit
        self.started_at = self.now()
        self.model_calls = 0
        self.tool_calls = 0
        self.repairs = 0
        self.stall_repeats = 0
        self.stall_action = ""
        #: The dimension that refused to go on ("" while the budget holds):
        #: ``model_calls``, ``tool_calls``, ``time`` or ``stalled``.
        self.stopped = ""
        self.stop_detail = ""
        self._last_fingerprint: str | None = None
        self._excluded = 0.0
        self._pause_started: float | None = None

    # -- clock ---------------------------------------------------------------
    def now(self) -> float:
        return (self._clock or monotonic)()

    @property
    def elapsed(self) -> float:
        """Seconds of the budget the run has used (waits for the user excluded)."""
        paused = self._excluded
        if self._pause_started is not None:
            paused += max(0.0, self.now() - self._pause_started)
        return max(0.0, self.now() - self.started_at - paused)

    @contextmanager
    def paused(self):
        """Time spent in here is not the run's: an approval wait is the
        user's time, not the model's."""
        self._pause_started = self.now()
        try:
            yield self
        finally:
            self._excluded += max(0.0, self.now() - self._pause_started)
            self._pause_started = None

    # -- queries ---------------------------------------------------------------
    def restore(self, used: dict) -> None:
        """Start already spent: what an interrupted attempt of the same task
        consumed is not given back (W5 / H14).  ``used`` is the ``used``
        section of a budget snapshot; its seconds count as elapsed time, the
        time the process was down does not."""
        self.model_calls = int(used.get("model_calls", 0) or 0)
        self.tool_calls = int(used.get("tool_calls", 0) or 0)
        self.repairs = int(used.get("repairs", 0) or 0)
        prior = max(0.0, float(used.get("seconds", 0.0) or 0.0))
        # elapsed = now - started_at - excluded: make it come out as *prior*
        self._excluded += max(0.0, self.now() - self.started_at - prior)

    def remaining(self, dimension: str) -> float:
        if dimension == "model_calls":
            return self.limits.model_calls_limit - self.model_calls
        if dimension == "tool_calls":
            return self.limits.tool_calls_limit - self.tool_calls
        if dimension == "repairs":
            return self.limits.max_repairs - self.repairs
        if dimension == "time":
            return self.limits.seconds_limit - self.elapsed
        raise ValueError(f"unknown budget dimension: {dimension!r}")

    def check(self, *dimensions: str) -> str:
        """The first dimension with no room for one more unit, "" when all fit.

        Time is always part of the check, and a run that has already stopped
        stays stopped.
        """
        if self.stopped:
            return self.stopped
        if self.remaining("time") <= 0:
            return "time"
        for dimension in dimensions:
            if self.remaining(dimension) <= 0:
                return dimension
        return ""

    # -- reservation -----------------------------------------------------------
    def reserve(self, dimension: str, iteration: int = 0) -> bool:
        """Take one unit of *dimension* before using it.  False — and the run
        is stopped — when there is none left; nothing is counted then."""
        stop = self.check(dimension)
        if stop:
            self.stop(stop, iteration=iteration)
            return False
        setattr(self, dimension, getattr(self, dimension) + 1)
        self._report("budget_updated", {"dimension": dimension}, iteration)
        return True

    def stop(self, reason: str, *, detail: str = "", iteration: int = 0) -> None:
        """Record why the run ends.  The first reason is the one that counts."""
        if self.stopped:
            return
        self.stopped = reason
        self.stop_detail = detail
        self._report("budget_exhausted", {"dimension": reason, "detail": detail}, iteration)

    def note_repairs(self, used: int) -> None:
        """The judge owns the repair count (it is derived from failed checks)."""
        self.repairs = used

    # -- stall -----------------------------------------------------------------
    def observe_round(
        self,
        fingerprint: str,
        *,
        workspace_changed: bool,
        action: str = "",
        iteration: int = 0,
    ) -> str:
        """"ok", "warn" (the model gets a notice) or "stalled" (the run stops).

        *fingerprint* identifies a round's actions and their results; a round
        with an empty fingerprint (nothing was executed) is not a candidate.
        """
        limit = self.limits.max_stall_repeats
        if not fingerprint or limit <= 0:
            return "ok"
        if workspace_changed or fingerprint != self._last_fingerprint:
            self.stall_repeats = 0 if workspace_changed else 1
            self._last_fingerprint = fingerprint
            self.stall_action = action
            return "ok"
        self.stall_repeats += 1
        self.stall_action = action
        if self.stall_repeats >= limit:
            self.stop("stalled", detail=action, iteration=iteration)
            return "stalled"
        if self.stall_repeats >= self.limits.stall_warn_at:
            self._report("stall_warning", {"repeats": self.stall_repeats, "action": action,
                                           "limit": limit}, iteration)
            return "warn"
        return "ok"

    # -- reporting -------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """What was used, what is left, and why the run stopped if it did."""
        return {
            "limits": self.limits.effective(),
            "used": {
                "model_calls": self.model_calls,
                "tool_calls": self.tool_calls,
                "repairs": self.repairs,
                "seconds": round(self.elapsed, 3),
            },
            "remaining": {
                "model_calls": max(0, self.limits.model_calls_limit - self.model_calls),
                "tool_calls": max(0, self.limits.tool_calls_limit - self.tool_calls),
                "seconds": round(max(0.0, self.remaining("time")), 3),
            },
            "stopped": self.stopped,
            "stop_detail": self.stop_detail,
            "stall": {
                "repeats": self.stall_repeats,
                "action": self.stall_action,
                "limit": self.limits.max_stall_repeats,
                "warn_at": self.limits.stall_warn_at,
            },
        }

    def _report(self, kind: str, payload: dict, iteration: int) -> None:
        if self._emit is not None:
            try:
                self._emit(kind, {**payload, **self.snapshot()}, iteration)
            except Exception:
                pass  # accounting must never break a run


def stall_fingerprint(observations: list[dict]) -> str:
    """Identity of a round's executed calls: tool, parameters and result.

    Two rounds with the same fingerprint did the same things and got the same
    answers.  Whether that is a stall also depends on the workspace version,
    which the caller knows (``BudgetTracker.observe_round``).
    """
    import hashlib
    import json

    parts = []
    for obs in observations:
        params = obs.get("params") or {}
        try:
            params_text = json.dumps(params, sort_keys=True, default=str)
        except (TypeError, ValueError):
            params_text = repr(params)
        result = (obs.get("output") or obs.get("error") or "") if obs.get("success") else f"!{obs.get('error', '')}"
        parts.append(f"{obs.get('tool_name', '')}|{params_text}|{int(bool(obs.get('success')))}|"
                     f"{hashlib.sha1(result.encode('utf-8', 'replace')).hexdigest()[:16]}")
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16] if parts else ""


def stall_action(observations: list[dict], limit: int = 80) -> str:
    """"search_files regex=needle" — what the model keeps doing, for the report."""
    names = []
    for obs in observations:
        params = obs.get("params") or {}
        first = next(iter(params.values()), "")
        names.append(f"{obs.get('tool_name', '?')} {first}".strip())
    text = ", ".join(dict.fromkeys(names))
    return text if len(text) <= limit else text[: limit - 1] + "…"
