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

    def test_registry_shape(self):
        ids = [t.id for t in ALL_TASKS]
        assert len(ids) == len(set(ids)), "task ids must be unique"
        assert len(ids) >= 20, f"expected >=20 tasks, got {len(ids)}"
        assert all(t.setup is not None and t.validate is not None for t in ALL_TASKS)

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

    # -- v0.10 expansion: id -> solved fixture writer -----------------------

    SOLUTIONS = {
        "fix_loop_bound": ("counter.py", "def count_up(n):\n    out = []\n    i = 1\n    while i <= n:\n        out.append(i)\n        i += 1\n    return out\n"),
        "fix_string_concat": ("label.py", "def make_label(name, count):\n    return name + ' x ' + str(count)\n"),
        "fix_exception_type": ("safe_div.py", "def divide(a, b):\n    try:\n        return a / b\n    except ZeroDivisionError:\n        return None\n"),
        "fix_mutable_default": ("bag.py", "def add_item(item, items=None):\n    if items is None:\n        items = []\n    items.append(item)\n    return items\n"),
        "fix_dict_get": ("settings.py", "DEFAULTS = {'host': 'localhost'}\n\ndef get_port(key, raise_if_missing=False):\n    if key not in DEFAULTS:\n        if raise_if_missing:\n            raise KeyError(key)\n        return 8000\n    return DEFAULTS[key]\n"),
        "fix_slice_bound": ("pager.py", "def first_page(items):\n    return items[:10]\n"),
        "fix_conditional": ("gate.py", "def is_adult(age):\n    return age >= 18\n"),
        "add_keyword_arg": ("shout.py", "def shout(text, suffix='!'):\n    return text.upper() + suffix\n"),
        "fix_fstring": ("fmt.py", "def greet(name):\n    return f'Hello, {name}!'\n"),
        "fix_missing_return": ("calc.py", "def double(x):\n    return x * 2\n"),
        "dedupe_list": ("dedupe.py", "def dedupe(items):\n    seen = set()\n    out = []\n    for it in items:\n        if it not in seen:\n            seen.add(it)\n            out.append(it)\n    return out\n"),
        "fix_class_attribute": ("counter2.py", "class Counter:\n    def __init__(self):\n        self.count = 0\n\n    def increment(self):\n        self.count += 1\n        return self.count\n"),
        "fix_strip": ("clean.py", "def clean(s):\n    return s.strip(' 0')\n"),
        "fix_max_min": ("scores.py", "def best(scores):\n    return max(scores)\n\n\ndef worst(scores):\n    return min(scores)\n"),
        "countdown_range": ("seq.py", "def countdown(n):\n    return list(range(n, 0, -1))\n"),
    }

    def test_expanded_task_fixtures(self):
        import tempfile
        from pathlib import Path

        for task in ALL_TASKS:
            solution = self.SOLUTIONS.get(task.id)
            if solution is None:
                continue  # covered by dedicated tests above
            fname, solved_source = solution
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                task.setup(root)
                ok_broken, _ = task.validate(root)
                assert not ok_broken, f"{task.id}: validator passed on broken fixture"
                (root / fname).write_text(solved_source, encoding="utf-8")
                ok_solved, detail = task.validate(root)
                assert ok_solved, f"{task.id}: validator failed on solved fixture: {detail}"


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
