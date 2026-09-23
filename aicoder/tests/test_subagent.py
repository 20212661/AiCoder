"""Tests for subagents — task parsing, silent IO, parallel runner (mocked)."""
from unittest.mock import MagicMock

from aicoder.subagent import (
    MAX_PARALLEL_SUBAGENTS,
    SilentIO,
    parse_tasks,
    run_subagents_parallel,
)


class TestParseTasks:
    def test_json_string_with_default_mode(self):
        tasks = parse_tasks('[{"task": "audit x"}]')
        assert tasks == [{"task": "audit x", "mode": "sniff"}]

    def test_plan_mode_opt_in(self):
        tasks = parse_tasks('[{"task": "t", "mode": "plan"}]')
        assert tasks[0]["mode"] == "plan"

    def test_act_mode_rejected(self):
        try:
            parse_tasks('[{"task": "t", "mode": "act"}]')
            raise AssertionError("act mode must be rejected")
        except ValueError as exc:
            assert "read-only" in str(exc)

    def test_empty_and_nonlist_rejected(self):
        for bad in ("[]", '"x"', "{}", "not json"):
            try:
                parse_tasks(bad)
                raise AssertionError(f"should reject {bad!r}")
            except ValueError:
                pass

    def test_missing_task_rejected(self):
        try:
            parse_tasks('[{"mode": "sniff"}]')
            raise AssertionError("should reject missing task")
        except ValueError as exc:
            assert "task" in str(exc)

    def test_max_five_tasks(self):
        payload = "[" + ",".join('{"task": "t%d"}' % i for i in range(6)) + "]"
        try:
            parse_tasks(payload)
            raise AssertionError("should reject 6 tasks")
        except ValueError as exc:
            assert "5" in str(exc)


class TestSilentIO:
    def test_captures_and_never_confirms(self):
        io = SilentIO()
        io.tool_output("hello")
        io.tool_error("bad")
        assert io.captured == ["hello", "[error] bad"]
        assert io.confirm_ask("anything?") is False

    def test_streaming_noop(self):
        io = SilentIO()
        io.print_streaming("x")
        io.print_assistant_output("y")
        assert io.captured == []

    def test_write_blocked_and_logged(self, tmp_path):
        io = SilentIO()
        io.write_text(str(tmp_path / "x.txt"), "data")
        assert any("blocked" in c for c in io.captured)
        assert not (tmp_path / "x.txt").exists()


class TestParallelRunner:
    def test_order_preserved_and_errors_isolated(self, monkeypatch):
        calls = []

        def fake_run(parent, task, mode):
            calls.append((task, mode))
            if task == "boom":
                raise RuntimeError("kaboom")
            return {"answer": f"done:{task}", "stats": {"model_calls": 1}, "log_tail": []}

        monkeypatch.setattr("aicoder.subagent.run_subagent", fake_run)
        results = run_subagents_parallel(
            None,
            [{"task": "a", "mode": "sniff"}, {"task": "boom", "mode": "sniff"}, {"task": "c", "mode": "plan"}],
        )
        assert results[0]["answer"] == "done:a"
        assert "kaboom" in results[1]["error"]
        assert results[2]["answer"] == "done:c"
        assert len(calls) == 3

    def test_parallel_cap(self):
        assert 1 <= MAX_PARALLEL_SUBAGENTS <= 5


class TestHandlerRegistration:
    def test_spawn_agent_in_act_tools(self):
        from aicoder.modes.config import ALL_TOOLS, tool_visible_in_mode

        assert "spawn_agent" in ALL_TOOLS
        assert tool_visible_in_mode("spawn_agent", "act")
        assert not tool_visible_in_mode("spawn_agent", "sniff")

    def test_dep_tools_in_read_only_set(self):
        from aicoder.modes.config import READ_ONLY_TOOLS

        assert "find_definition" in READ_ONLY_TOOLS
        assert "find_importers" in READ_ONLY_TOOLS

    def test_invalid_tasks_fail_gracefully(self):
        from aicoder.tools.executor import ToolCoordinator, ToolExecutor
        from aicoder.tools.handlers.spawn_agent_handler import SpawnAgentHandler
        from aicoder.tools.result import ToolCall

        coord = ToolCoordinator()
        coord.register(SpawnAgentHandler())
        executor = ToolExecutor(coord, MagicMock())
        result = executor.execute(
            ToolCall(name="spawn_agent", params={"tasks": "garbage"}),
            skip_permission=True,
        )
        assert not result.success
        assert "Invalid tasks" in result.output
