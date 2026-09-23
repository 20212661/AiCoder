"""Benchmark runner — stage a fixture, run the agent once, validate, report.

Per-task metrics come from the session's persisted event log (the same files
``aicoder trace`` reads): model calls / tokens via ``model_call`` events, tool
calls and failures via ``tool_*`` events. Validators never look at the
transcript — only at the produced artifact.

Requires an API key; refuses to run otherwise. Harness logic (metrics,
validators, fixtures) is fully testable offline — see test_benchmark.py.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .tasks import ALL_TASKS, BenchmarkTask, get_task


@dataclass
class TaskResult:
    task_id: str
    success: bool = False
    detail: str = ""
    latency_s: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    tool_failures: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_model_calls: int = 0
    error: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class BenchmarkReport:
    results: list[TaskResult] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        if not self.results:
            return 0.0
        return sum(1 for r in self.results if r.success) / len(self.results)

    def to_dict(self) -> dict:
        return {
            "tasks": len(self.results),
            "success": sum(1 for r in self.results if r.success),
            "success_rate": round(self.success_rate, 3),
            "avg_model_calls": _avg(self.results, lambda r: r.model_calls),
            "avg_tool_calls": _avg(self.results, lambda r: r.tool_calls),
            "avg_input_tokens": _avg(self.results, lambda r: r.input_tokens),
            "avg_output_tokens": _avg(self.results, lambda r: r.output_tokens),
            "avg_latency_s": round(_avg(self.results, lambda r: r.latency_s), 2),
            "results": [r.to_dict() for r in self.results],
        }


def _avg(results, getter) -> float:
    if not results:
        return 0.0
    return round(sum(getter(r) for r in results) / len(results), 2)


def collect_task_metrics(events_file: str) -> dict:
    """Summarize a task run's event file into metric fields for TaskResult."""
    from ..observability.trace import summarize

    events = []
    if events_file and os.path.exists(events_file):
        from ..observability.trace import load_events

        events = load_events(events_file)
    s = summarize(events)
    return {
        "model_calls": s.model_calls,
        "tool_calls": s.tool_calls,
        "tool_failures": s.tool_failures,
        "input_tokens": s.input_tokens,
        "output_tokens": s.output_tokens,
        "estimated_model_calls": s.estimated_model_calls,
    }


def run_task(task: BenchmarkTask, model_name: str | None = None) -> TaskResult:
    """Stage the fixture, run the agent once, validate the artifact."""
    result = TaskResult(task_id=task.id)
    prev_cwd = os.getcwd()

    from ..main import _check_api_key
    from ..models import DEFAULT_MODEL_NAME, Model
    from ..io import InputOutput
    from ..coders.base_coder import Coder

    model_name = model_name or DEFAULT_MODEL_NAME
    if not _check_api_key(model_name):
        result.error = "no API key configured for the default model"
        return result

    with tempfile.TemporaryDirectory(prefix=f"aicoder-bench-{task.id}-") as tmp:
        try:
            tmp_path = Path(tmp)
            task.setup(tmp_path)
            os.chdir(tmp)

            model = Model(model_name=model_name)
            coder = Coder.create(
                main_model=model,
                io=InputOutput(pretty=False, yes=True),
                auto_commits=False,
            )
            coder.tool_exec_state.mode = task.mode
            coder.tool_executor.set_mode(task.mode)

            start = time.monotonic()
            coder.run(with_message=task.prompt)
            result.latency_s = round(time.monotonic() - start, 2)

            ok, detail = task.validate(tmp_path)
            result.success = ok
            result.detail = detail

            events_file = os.path.join(
                tmp, ".aicoder", "events",
                # Coder created without explicit session id registers under
                # "default" (see AgentAppRunner) — match that key for stats
                f"{coder.session_id or 'default'}.jsonl",
            )
            result.__dict__.update(collect_task_metrics(events_file))
        except Exception as exc:  # harness must never crash the batch
            result.error = f"{type(exc).__name__}: {exc}"
        finally:
            os.chdir(prev_cwd)

    return result


def run_benchmark(
    task_id: str | None = None,
    model_name: str | None = None,
) -> BenchmarkReport:
    tasks = [get_task(task_id)] if task_id else list(ALL_TASKS)
    tasks = [t for t in tasks if t is not None]
    report = BenchmarkReport()
    for t in tasks:
        print(f"=== {t.id} — {t.description}")
        r = run_task(t, model_name=model_name)
        mark = "PASS" if r.success else "FAIL"
        print(
            f"    {mark}  {r.latency_s}s  model={r.model_calls} tools={r.tool_calls} "
            f"tokens {r.input_tokens}/{r.output_tokens}"
            + (f"  err={r.error}" if r.error else "")
        )
        if not r.success and r.detail:
            print(f"    detail: {r.detail[:200]}")
        report.results.append(r)
    return report


def render_report(report: BenchmarkReport) -> str:
    d = report.to_dict()
    lines = [
        "AiCoder Benchmark",
        f"  tasks          {d['tasks']}",
        f"  success        {d['success']}",
        f"  success rate   {d['success_rate'] * 100:.1f}%",
        f"  avg model calls {d['avg_model_calls']}",
        f"  avg tool calls  {d['avg_tool_calls']}",
        f"  avg tokens in/out {d['avg_input_tokens']}/{d['avg_output_tokens']}",
        f"  avg latency     {d['avg_latency_s']}s",
    ]
    return "\n".join(lines)


def run_benchmark_cli(
    task_id: str | None = None,
    json_path: str | None = None,
    list_only: bool = False,
    model_name: str | None = None,
) -> int:
    if list_only:
        for t in ALL_TASKS:
            print(f"{t.id:<20} [{t.mode}] {t.description}  ({', '.join(t.tags)})")
        return 0

    # The benchmark subcommand returns from main() before the general config
    # load — apply settings.env (API keys) here so ~/.aicoder/settings.json
    # works for benchmark runs too.
    from ..config import apply_env_vars, load_settings

    apply_env_vars(load_settings())

    if task_id and get_task(task_id) is None:
        print(f"Unknown task: {task_id}. Use --list to see available tasks.")
        return 1

    report = run_benchmark(task_id=task_id, model_name=model_name)
    print()
    print(render_report(report))

    if json_path:
        Path(json_path).write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Report written to {json_path}")
    return 0 if report.success_rate == 1.0 else (1 if report.results else 2)
