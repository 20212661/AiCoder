"""Tests for the coding benchmark — validators, metrics, CLI (offline)."""
import json

from aicoder.benchmark.runner import (
    BenchmarkReport,
    TaskResult,
    collect_task_metrics,
    render_report,
    run_benchmark_cli,
)
from aicoder.benchmark.tasks import ALL_TASKS, get_task


class TestTaskFixtures:
    """Validators must fail on the staged fixture and pass on the solved one."""

    def _check(self, task, solve):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task.setup(root)
            ok_broken, _ = task.validate(root)
            assert not ok_broken, f"{task.id}: validator passed on broken fixture"

            solve(root)
            ok_solved, detail = task.validate(root)
            assert ok_solved, f"{task.id}: validator failed on solved fixture: {detail}"

    def test_fix_import_error(self):
        def solve(root):
            (root / "utils.py").write_text(
                "from helpers import compute_total\n\n"
                "def report(items):\n    return compute_total(items)\n",
                encoding="utf-8",
            )

        self._check(get_task("fix_import_error"), solve)

    def test_add_validation(self):
        def solve(root):
            (root / "divider.py").write_text(
                "def divide(a, b):\n"
                "    if b == 0:\n"
                "        raise ValueError('b must not be zero')\n"
                "    return a / b\n",
                encoding="utf-8",
            )

        self._check(get_task("add_validation"), solve)

    def test_rename_symbol(self):
        def solve(root):
            (root / "shapes.py").write_text(
                "def rectangle_area(w, h):\n    return w * h\n", encoding="utf-8"
            )
            (root / "report.py").write_text(
                "from shapes import rectangle_area\n\n"
                "def total(a, b):\n    return rectangle_area(a[0], a[1]) + rectangle_area(b[0], b[1])\n",
                encoding="utf-8",
            )

        self._check(get_task("rename_symbol"), solve)

    def test_fix_off_by_one(self):
        def solve(root):
            (root / "stats.py").write_text(
                "def average(numbers):\n    return sum(numbers) / len(numbers)\n",
                encoding="utf-8",
            )

        self._check(get_task("fix_off_by_one"), solve)

    def test_write_new_module(self):
        def solve(root):
            (root / "greeter.py").write_text(
                "def greet(name):\n"
                "    if not name:\n"
                "        raise ValueError('name must not be empty')\n"
                "    return 'hello, ' + name\n",
                encoding="utf-8",
            )

        self._check(get_task("write_new_module"), solve)

    def test_registry_shape(self):
        ids = [t.id for t in ALL_TASKS]
        assert len(ids) == len(set(ids)), "task ids must be unique"
        assert all(t.setup is not None and t.validate is not None for t in ALL_TASKS)


class TestMetrics:
    def test_collect_task_metrics_from_event_file(self, tmp_path):
        events = [
            {"event_id": "e1", "session_id": "s", "iteration": 0, "kind": "model_call",
             "payload": {"model": "m", "input_tokens": 100, "output_tokens": 20,
                         "duration_ms": 500, "estimated": False}},
            {"event_id": "e2", "session_id": "s", "iteration": 0, "kind": "tool_call",
             "payload": {"tool_name": "edit_file", "tool_input": {}}},
            {"event_id": "e3", "session_id": "s", "iteration": 0, "kind": "tool_error",
             "payload": {"error": "x", "tool_meta": {"success": False, "tool_name": "edit_file"}}},
        ]
        path = tmp_path / "s.jsonl"
        path.write_text(
            "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8"
        )

        metrics = collect_task_metrics(str(path))
        assert metrics["model_calls"] == 1
        assert metrics["tool_calls"] == 1
        assert metrics["tool_failures"] == 1
        assert metrics["input_tokens"] == 100
        assert metrics["output_tokens"] == 20

    def test_collect_task_metrics_missing_file(self):
        metrics = collect_task_metrics("")
        assert metrics["model_calls"] == 0

    def test_report_aggregation(self):
        report = BenchmarkReport(results=[
            TaskResult(task_id="a", success=True, latency_s=2.0, model_calls=3,
                       tool_calls=4, input_tokens=100, output_tokens=50),
            TaskResult(task_id="b", success=False, latency_s=4.0, model_calls=5,
                       tool_calls=6, input_tokens=300, output_tokens=150),
        ])
        assert report.success_rate == 0.5
        d = report.to_dict()
        assert d["success"] == 1
        assert d["avg_model_calls"] == 4.0
        assert d["avg_latency_s"] == 3.0

        text = render_report(report)
        assert "success rate   50.0%" in text


class TestCli:
    def test_list_tasks(self, capsys):
        rc = run_benchmark_cli(list_only=True)
        out = capsys.readouterr().out
        assert rc == 0
        for t in ALL_TASKS:
            assert t.id in out

    def test_unknown_task_rejected(self, capsys):
        rc = run_benchmark_cli(task_id="nonexistent")
        assert rc == 1
        assert "Unknown task" in capsys.readouterr().out

    def test_run_task_refuses_without_api_key(self, monkeypatch):
        from aicoder.benchmark import runner as runner_mod

        monkeypatch.setattr("aicoder.main._check_api_key", lambda name: None)
        task = get_task("fix_import_error")
        result = runner_mod.run_task(task)
        assert not result.success
        assert "API key" in result.error
