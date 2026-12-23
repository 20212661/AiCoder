"""Runner layer for agent model interaction — design doc §6.

Registries are keyed by RUN (``run_id``), not by session (W2 / H04): one
attempt at a task owns its coder, runner and guard, and the key disappears
when the attempt ends.  Sessions without an id used to share the key
``"default"``; a run_id is unique, so nothing can be shared by accident.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aicoder.harness.result import RunContext
    from aicoder.runners.base_agent_runner import BaseAgentRunner

_runner_registry: dict[str, "BaseAgentRunner"] = {}
_run_registry: dict[str, "RunContext"] = {}


def new_run_id() -> str:
    return f"run-{uuid.uuid4().hex[:12]}"


def register_runner(session_id: str, runner: "BaseAgentRunner") -> None:
    _runner_registry[session_id] = runner


def get_runner(session_id: str) -> "BaseAgentRunner | None":
    return _runner_registry.get(session_id)


def unregister_runner(session_id: str) -> None:
    _runner_registry.pop(session_id, None)


def register_run(run: "RunContext") -> None:
    _run_registry[run.run_id] = run


def get_run(run_id: str) -> "RunContext | None":
    return _run_registry.get(run_id)


def unregister_run(run_id: str) -> None:
    _run_registry.pop(run_id, None)
