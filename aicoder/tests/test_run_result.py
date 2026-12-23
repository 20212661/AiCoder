"""W2 / H05 — RunResult, run identity and the exactly-once terminal record.

Covers what the acceptance scenarios of test_completion.py rest on:

  * ``RunResult`` serializes / deserializes, also from older partial dicts
  * events carry ``run_id``; events written before W2 still deserialize
  * ``RunContext.finish`` writes ONE ``run_finished`` event, whichever path
    reaches it first (finalize, exception, cancellation)
  * ``Coder.run()`` still returns text; ``run_task`` returns the result
  * runs are isolated: registries keyed by run_id, cleaned on exit, and
    run-scoped state starts fresh for every attempt
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from aicoder.coders.base_coder import Coder
from aicoder.events.backend import InMemoryEventBackend
from aicoder.events.file_store import FileEventBackend
from aicoder.events.serializer import event_from_dict, event_to_dict
from aicoder.events.store import AgentEventStore
from aicoder.events.types import AgentEventRecord
from aicoder.exceptions import LLMError
from aicoder.graph import state as graph_state
from aicoder.graph.state import coder_run_key
from aicoder.harness.completion import TaskSpec
from aicoder.harness.result import (
    TERMINAL_STATUSES,
    RUN_FINISHED_EVENT,
    RUN_STARTED_EVENT,
    RunContext,
    RunResult,
    Usage,
    result_text,
)
from aicoder.recovery import checkpoint_guard as guard_module
from aicoder.runners import _run_registry, _runner_registry
from aicoder.tests import run_harness as h
from aicoder.tests.conftest import FakeIO, make_graph_coder
from aicoder.tools.result import ExecutionState, file_digest


# ---------------------------------------------------------------------------
# RunResult
# ---------------------------------------------------------------------------


class TestRunResult:
    def test_roundtrip(self):
        result = RunResult(
            run_id="run-1", status="unverified", finish_reason="evidence_missing",
            final_response="Done.", reason="缺少检查证据", session_id="s", task_id="t",
            changed_files={"a.py": "d1"}, unresolved_changes=1,
            checks=[{"task_id": "syntax_check", "status": "skipped"}],
            unmet=["缺少检查证据：syntax_check a.py"], rejected=[{"tool_name": "x", "by": "user"}],
            usage=Usage(model_calls=2, input_tokens=10, output_tokens=5, cost_usd=0.0),
            phase="done", started_at=1.0, finished_at=2.0, duration_ms=1000,
        )
        again = RunResult.from_dict(json.loads(json.dumps(result.to_dict())))
        assert again == result

    def test_from_partial_and_older_dicts(self):
        """A dict written before a field existed still loads."""
        result = RunResult.from_dict({"run_id": "r", "status": "succeeded"})
        assert (result.status, result.finish_reason, result.changed_files) == ("succeeded", "", {})
        assert RunResult.from_dict({}).status == "running"
        assert RunResult.from_dict({"status": "failed", "no_longer_a_field": 1}).run_id == ""

    def test_terminal_and_ok(self):
        ok = RunResult(run_id="r", status="succeeded")
        assert ok.terminal and ok.ok
        running = RunResult(run_id="r", status="running")
        assert not running.terminal and not running.ok
        for status in TERMINAL_STATUSES:
            assert RunResult(run_id="r", status=status).terminal

    def test_result_text_keeps_the_coder_run_contract(self):
        assert result_text(None) is None
        assert result_text(RunResult(run_id="r", status="succeeded", final_response="hi")) == "hi"
        assert result_text(RunResult(run_id="r", status="failed", finish_reason="checks_failed",
                                     final_response="I tried")) == "I tried"
        for reason in ("llm_error", "runtime_error", "user_cancelled"):
            assert result_text(RunResult(run_id="r", status="failed", finish_reason=reason,
                                         final_response="x")) is None


class TestUsage:
    def test_aggregates_model_and_tool_call_events(self):
        events = [
            {"kind": "model_call", "payload": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01}},
            {"kind": "tool_call"},
            {"kind": "tool_call"},
            {"kind": "model_call", "payload": {"input_tokens": 7, "output_tokens": 3, "estimated": True}},
            {"kind": "step_started"},
        ]
        usage = Usage.from_events(events)
        assert (usage.model_calls, usage.tool_calls) == (2, 2)
        assert (usage.input_tokens, usage.output_tokens) == (17, 8)
        assert usage.cost_usd == 0.01 and usage.estimated is True

    def test_no_cost_information_is_none_not_zero(self):
        usage = Usage.from_events([{"kind": "model_call", "payload": {"input_tokens": 1}}])
        assert usage.cost_usd is None


# ---------------------------------------------------------------------------
# Events carry the run id; old events still load
# ---------------------------------------------------------------------------

# Exactly what the serializer wrote before W2 (no run_id key).
OLD_EVENT = {
    "event_id": "e1", "session_id": "s1", "iteration": 0, "kind": "tool_call",
    "payload": {"tool_name": "read_file", "tool_input": {"path": "a.py"}},
    "created_at": 1734567890.0,
}


class TestRunIdOnEvents:
    def test_old_event_sample_deserializes(self):
        ev = event_from_dict(OLD_EVENT)
        assert ev.run_id == ""
        assert ev.kind == "tool_call" and ev.payload["tool_input"] == {"path": "a.py"}

    def test_old_dict_is_written_back_unchanged(self):
        assert event_to_dict(event_from_dict(OLD_EVENT)) == OLD_EVENT

    def test_event_with_run_id_roundtrips(self):
        ev = AgentEventRecord(event_id="e", session_id="s", iteration=0, kind="run_finished",
                              payload={}, run_id="run-9")
        assert event_to_dict(ev)["run_id"] == "run-9"
        assert event_from_dict(event_to_dict(ev)).run_id == "run-9"

    def test_store_stamps_every_event_with_the_current_run(self, tmp_path):
        store = AgentEventStore("s1", backend=FileEventBackend(session_id="s1", root=str(tmp_path)))
        store.append(iteration=0, kind="step_started")
        store.run_id = "run-2"
        store.append(iteration=0, kind="tool_call")
        store.append(iteration=-1, kind=RUN_FINISHED_EVENT)
        lines = [json.loads(line) for line in
                 (tmp_path / ".aicoder" / "events" / "s1.jsonl").read_text().splitlines()]
        assert ["run_id" in line for line in lines] == [False, True, True]
        assert {line.get("run_id") for line in lines[1:]} == {"run-2"}

    def test_memory_backend_keeps_the_run_id(self):
        store = AgentEventStore("s1")
        store.run_id = "run-3"
        assert store.append(iteration=0, kind="tool_call").run_id == "run-3"

    def test_replay_views_ignore_run_level_events(self):
        from aicoder.events.replay import replay_runtime_view

        started = AgentEventRecord("a", "s", -1, RUN_STARTED_EVENT, {"run_id": "r"})
        finished = AgentEventRecord("b", "s", -1, RUN_FINISHED_EVENT, {"status": "succeeded"})
        step = AgentEventRecord("c", "s", 0, "step_started", {"step_id": "x"})
        assert [e["iteration"] for e in replay_runtime_view([started, finished, step])] == [0]


# ---------------------------------------------------------------------------
# Exactly one terminal record
# ---------------------------------------------------------------------------


class TestRunContextFinish:
    def _run(self):
        return RunContext(run_id="run-1", session_id="s", task_id="t", started_at=100.0)

    def test_finish_is_idempotent(self):
        store = AgentEventStore("s")
        run = self._run()
        first = run.finish(RunResult(run_id="run-1", status="succeeded"), store)
        second = run.finish(RunResult(run_id="run-1", status="cancelled"), store)
        assert second is first and first.status == "succeeded"
        assert [e.kind for e in store.all_events()] == [RUN_FINISHED_EVENT]

    def test_finish_fills_identity_and_refuses_running(self):
        run = self._run()
        with patch("aicoder.harness.result.time.time", return_value=102.5):
            result = run.finish(RunResult(run_id="", status="running"), AgentEventStore("s"))
        assert result.status == "failed" and result.finish_reason == "not_terminal"
        assert (result.run_id, result.session_id, result.task_id) == ("run-1", "s", "t")
        assert result.duration_ms == 2500

    def test_terminal_event_carries_the_whole_result(self):
        store = AgentEventStore("s")
        run = self._run()
        run.finish(RunResult(run_id="run-1", status="blocked", reason="user said no"), store)
        payload = store.all_events()[0].payload
        assert payload["status"] == "blocked" and payload["reason"] == "user said no"
        assert json.dumps(payload)  # serializable, for the JSONL file

    def test_result_is_recorded_even_if_the_event_cannot_be_written(self):
        class Broken:
            def append(self, **kw):
                raise OSError("disk full")

        result = self._run().finish(RunResult(run_id="run-1", status="failed"), Broken())
        assert result.status == "failed"


def _terminal_statuses(root, session="sess-test"):
    return [(e["payload"]["status"], e["payload"]["finish_reason"]) for e in h.finished(root, session)]


class TestOneTerminalEventPerRun:
    def test_normal_finalize(self, tmp_path):
        coder = h.make_coder(tmp_path, ["Just an answer."], session=None)
        result = h.run(coder, expect_change=False)
        assert result.status == "succeeded"
        kinds = [e["kind"] for e in h.events(tmp_path, "default")]
        assert kinds.count(RUN_STARTED_EVENT) == 1 and kinds.count(RUN_FINISHED_EVENT) == 1
        assert kinds[-1] == RUN_FINISHED_EVENT
        terminal = h.finished(tmp_path, "default")[0]["payload"]
        assert terminal["run_id"] == result.run_id and terminal["status"] == "succeeded"
        assert all(e.get("run_id") == result.run_id for e in h.events(tmp_path, "default"))

    def test_llm_error(self, tmp_path):
        model = MagicMock()
        model.name = "bad-model"
        model.capabilities = SimpleNamespace(supports_tools=False, supports_streaming=True)
        model.max_input_tokens = 128000
        model.token_count = lambda messages: 0
        model.send_completion = MagicMock(side_effect=LLMError("bad-model", "API down"))
        coder = h.make_coder(tmp_path, [], session=None)
        coder.main_model = model
        result = h.run(coder)
        assert (result.status, result.finish_reason) == ("failed", "llm_error")
        assert "API down" in result.error and result_text(result) is None
        assert _terminal_statuses(tmp_path, "default") == [("failed", "llm_error")]
        assert any("LLM API FAILURE" in e for e in coder.io.errors)

    def test_unexpected_exception_in_the_graph(self, tmp_path):
        from aicoder.agent_runtime import AgentRuntime
        coder = h.make_coder(tmp_path, [], session=None)
        runtime = AgentRuntime(coder)
        runtime.graph = MagicMock()
        runtime.graph.invoke = MagicMock(side_effect=RuntimeError("boom"))
        with patch("aicoder.coders.message_builder.build_system_messages"), \
             patch("aicoder.coders.message_builder.build_chat_files_messages"), \
             patch("aicoder.coders.message_builder.build_mode_messages"):
            result = runtime.run_turn(TaskSpec(goal="x"))
        assert (result.status, result.finish_reason) == ("failed", "runtime_error")
        assert any("Runtime error: boom" in e for e in coder.io.errors)
        assert _terminal_statuses(tmp_path, "default") == [("failed", "runtime_error")]

    def test_cancellation_through_the_io_flag(self, tmp_path):
        class CancelOnApproval(FakeIO):
            def request_structured_approval(self, kind, desc, preview):
                self.cancel_requested = True   # the user approves, then cancels
                return True

        coder = h.make_coder(tmp_path, ["Writing.\n" + h.write("bad.py", "def x(:"), "Done."], session=None,
                             io=CancelOnApproval())
        result = h.run(coder)
        assert (result.status, result.finish_reason) == ("cancelled", "user_cancelled")
        assert not (tmp_path / "bad.py").exists(), "cancelled before the write was executed"
        assert result_text(result) is None
        assert result.usage.model_calls == 1, "usage up to the cancellation is still reported"
        assert _terminal_statuses(tmp_path, "default") == [("cancelled", "user_cancelled")]

    def test_keyboard_interrupt_persists_then_propagates(self, tmp_path):
        from aicoder.agent_runtime import AgentRuntime
        coder = h.make_coder(tmp_path, ["Answer."], session=None)
        coder.main_model.send_completion = MagicMock(side_effect=KeyboardInterrupt)
        with patch("aicoder.coders.message_builder.build_system_messages"), \
             patch("aicoder.coders.message_builder.build_chat_files_messages"), \
             patch("aicoder.coders.message_builder.build_mode_messages"):
            with pytest.raises(KeyboardInterrupt):
                AgentRuntime(coder).run_turn(TaskSpec(goal="x"))
        assert _terminal_statuses(tmp_path, "default") == [("cancelled", "user_cancelled")]
        _assert_clean(coder)

    def test_cancel_flag_is_reset_for_the_next_run(self, tmp_path):
        coder = h.make_coder(tmp_path, ["One.", "Two."], session=None)
        coder.io.cancel_requested = True   # left over from an idle-time cancel
        assert h.run(coder, expect_change=False).status == "succeeded"
        assert coder.io.cancel_requested is False

    def test_every_exit_emits_run_started_first(self, tmp_path):
        coder = h.make_coder(tmp_path, ["Hi."], session=None)
        h.run(coder)
        all_events = h.events(tmp_path, "default")
        assert all_events[0]["kind"] == RUN_STARTED_EVENT
        started = all_events[0]["payload"]
        assert started["expect_change"] is True
        # W3: the defaults are what each project kind needs
        assert started["required_checks"] == ["syntax_check", "type_check", "project_tests"]
        assert started["session_id"] == "default" and started["task_id"].startswith("task-")


# ---------------------------------------------------------------------------
# Coder.run() compatibility + structured entry
# ---------------------------------------------------------------------------


def _real_coder():
    from aicoder.io import InputOutput
    from aicoder.models import Model
    return Coder.create(main_model=Model("machao-flash"), edit_format="whole",
                        io=InputOutput(pretty=False, yes=True))


class TestCoderEntryPoints:
    def test_run_with_message_still_returns_text(self):
        coder = _real_coder()
        fake_runtime = MagicMock()
        fake_runtime.run_user_turn.return_value = "ok-from-runtime"
        with patch("aicoder.agent_runtime._create_runtime", return_value=fake_runtime):
            assert coder.run(with_message="hello") == "ok-from-runtime"
        fake_runtime.run_user_turn.assert_called_once_with("hello")

    def test_run_task_returns_the_structured_result(self):
        coder = _real_coder()
        fake_runtime = MagicMock()
        fake_runtime.run_turn.return_value = RunResult(run_id="run-x", status="succeeded")
        with patch("aicoder.agent_runtime._create_runtime", return_value=fake_runtime):
            result = coder.run_task(TaskSpec(goal="hello"))
        assert result is fake_runtime.run_turn.return_value
        assert fake_runtime.run_turn.call_args.args[0].goal == "hello"

    def test_run_user_turn_text_comes_from_the_result(self, tmp_path):
        coder = h.make_coder(tmp_path, ["The answer is 42.", "The answer is 42."])
        from aicoder.agent_runtime import AgentRuntime
        with patch("aicoder.coders.message_builder.build_system_messages") as s, \
             patch("aicoder.coders.message_builder.build_chat_files_messages") as c, \
             patch("aicoder.coders.message_builder.build_mode_messages") as m, \
             patch("aicoder.repo.GitRepo.get_commit_message", return_value="x"):
            s.return_value = [{"role": "system", "content": "sys"}]
            c.return_value = []
            m.return_value = []
            # act mode expects a change, so a bare answer gets one reminder;
            # the text returned is still the model's final response.
            assert AgentRuntime(coder).run_user_turn("q") == "The answer is 42."


# ---------------------------------------------------------------------------
# Run isolation (H04)
# ---------------------------------------------------------------------------


def _registries():
    return (set(graph_state._coder_registry), set(_runner_registry),
            set(guard_module._guard_registry), set(_run_registry))


def _run_keys():
    """Only the keys runs create.  Other tests leave their own session-keyed
    entries behind (``invoke_graph`` never unregisters), so isolation is
    asserted about run keys, not about an empty registry."""
    return tuple({k for k in reg if k.startswith("run-")} for reg in _registries())


def _assert_clean(coder) -> None:
    assert _run_keys() == (set(), set(), set(), set())
    assert graph_state._coder_registry.get(coder_run_key(coder)) is None


class TestRunIsolation:
    def test_registries_are_keyed_by_run_id_and_cleaned_after(self, tmp_path):
        coder = h.make_coder(tmp_path, ["Hi."], session=None)
        seen = {}
        runtime_holder = {}

        from aicoder.agent_runtime import AgentRuntime
        original = AgentRuntime.run_turn

        def spy(self, spec):
            runtime_holder["rt"] = self
            real_invoke = self.graph.invoke

            def recording(state, *a, **kw):
                seen["keys"] = _run_keys()
                seen["state_run_id"] = state.get("run_id")
                seen["coder_key"] = coder._run_id
                return real_invoke(state, *a, **kw)

            self.graph.invoke = recording
            return original(self, spec)

        with patch.object(AgentRuntime, "run_turn", spy):
            result = h.run(coder)
        assert seen["keys"] == ({result.run_id}, {result.run_id}, {result.run_id}, {result.run_id})
        assert seen["state_run_id"] == result.run_id == seen["coder_key"]
        assert result.run_id != "default" and result.run_id.startswith("run-")
        _assert_clean(coder)
        assert coder._run_id is None

    def test_two_runs_of_one_session_get_distinct_ids_and_fresh_state(self, tmp_path):
        (tmp_path / "a.py").write_text(h.BROKEN, encoding="utf-8")
        (tmp_path / "b.py").write_text("x = 1\n", encoding="utf-8")
        coder = h.make_coder(
            tmp_path,
            ["Fix a.\n" + h.edit("a.py", "return a + (", "return a + b"), "Done.",
             "Edit b.\n" + h.edit("b.py", "x = 1", "x = 2"), "Done."],
            confirm=[True, True],
        )
        first = h.run(coder, "fix a.py")
        second = h.run(coder, "edit b.py")
        assert first.run_id != second.run_id
        assert first.status == second.status == "succeeded"
        # Run 2's result knows nothing about run 1's file …
        assert list(second.changed_files) == ["b.py"]
        assert second.checks and all(list(c["files"]) == ["b.py"] for c in second.checks)
        # … and the ledger was reset at the start of run 2.
        assert coder.touched.all() == ["b.py"]
        assert len(h.finished(tmp_path)) == 2

    def test_two_id_less_sessions_do_not_share_a_key_even_when_nested(self, tmp_path):
        """The old key ``"default"`` let a nested run overwrite the outer
        run's coder and then unregister it — the outer run's tools silently
        stopped executing."""
        other = tmp_path / "other"
        other.mkdir()
        nested = h.make_coder(other, ["Inner.\n" + h.write("inner.txt", "x"), "Inner done."],
                              session=None, confirm=[True])

        class RunsNestedOnApproval(FakeIO):
            fired = False

            def request_structured_approval(self, kind, desc, preview):
                if not self.fired:
                    self.fired = True
                    self.nested_result = h.run(nested, "inner task")
                return True

        outer = h.make_coder(tmp_path, ["Outer.\n" + h.write("outer.txt", "y"), "Outer done."],
                             session=None, io=RunsNestedOnApproval())
        result = h.run(outer, "outer task")
        assert result.status == "succeeded", result.reason
        assert (tmp_path / "outer.txt").read_text() == "y"
        assert (other / "inner.txt").read_text() == "x"
        assert outer.io.nested_result.run_id != result.run_id
        _assert_clean(outer)
        _assert_clean(nested)

    def test_a_run_does_not_inherit_the_previous_rejection(self, tmp_path):
        coder = h.make_coder(
            tmp_path,
            ["Writing.\n" + h.write("a.py", "def x(:"), "Fine.",
             "Writing.\n" + h.write("b.py", "def y():\n    pass\n"), "Done."],
            confirm=[False, True, True],
        )
        first = h.run(coder, "write a")
        second = h.run(coder, "write b")
        assert (first.status, first.finish_reason) == ("blocked", "key_operation_rejected")
        assert second.status == "succeeded" and second.rejected == [] and second.unmet == []
        assert list(second.changed_files) == ["b.py"]

    def test_cancel_and_rejection_flags_are_per_run(self, tmp_path):
        coder = h.make_coder(tmp_path, ["One.", "Two."], session=None)
        h.run(coder)
        state = coder.tool_exec_state
        assert isinstance(state, ExecutionState)
        state.did_reject_tool = True
        state.had_file_edits = True
        h.run(coder)
        assert state.did_reject_tool is False and state.had_file_edits is False


class TestStepBoundaryKeepsRunState:
    def test_begin_step_keeps_run_scoped_facts(self):
        state = ExecutionState()
        state.had_file_edits = True
        state.did_reject_tool = True
        state.repeated_call_count = 2
        state.consecutive_mistake_count = 3
        state.last_tool_name, state.last_tool_params = "read_file", {"path": "a"}
        state.begin_step()
        assert state.had_file_edits and state.did_reject_tool
        assert (state.repeated_call_count, state.consecutive_mistake_count) == (2, 3)
        assert (state.last_tool_name, state.last_tool_params) == ("read_file", {"path": "a"})

    def test_reset_starts_a_fresh_run(self):
        state = ExecutionState()
        state.had_file_edits = state.did_reject_tool = True
        state.repeated_call_count = 2
        state.reset()
        assert not state.had_file_edits and not state.did_reject_tool and state.repeated_call_count == 0

    def test_repeated_call_across_steps_is_detected(self):
        state = ExecutionState()
        for _ in range(2):          # same call in two consecutive model steps
            state.begin_step()
            state.on_success("read_file", {"path": "a"})
        state.begin_step()
        state.on_success("read_file", {"path": "a"})
        state.begin_step()
        state.on_success("read_file", {"path": "a"})
        assert state.is_looping

    def test_edit_record_survives_later_model_calls(self, tmp_path):
        """W2-1: the edit is still recorded after two more model calls."""
        (tmp_path / "calc.py").write_text(h.BROKEN, encoding="utf-8")
        coder = h.make_coder(
            tmp_path,
            ["Fix.\n" + h.edit("calc.py", "return a + (", "return a + b"),
             "Look.\n" + h.read("calc.py"), "Done."],
            confirm=[True],
        )
        result = h.run(coder, "fix calc.py")
        assert result.usage.model_calls == 3
        assert result.changed_files == {"calc.py": file_digest(str(tmp_path / "calc.py"))}


class TestCheckpointGuardIsRunScoped:
    def test_guard_only_counts_the_current_run(self):
        from aicoder.recovery.checkpoint_guard import CheckpointGuard

        store = AgentEventStore("s")
        # An earlier run of the same session completed this exact tool call.
        store.run_id = "run-old"
        store.append(iteration=0, kind="tool_call", payload={
            "step_id": "old", "tool_name": "write_file", "tool_input": {"path": "a.py", "content": "x"},
            "tool_call_id": "tc_old",
        })
        store.append(iteration=0, kind="tool_result", payload={
            "step_id": "old", "observation": "ok", "tool_call_id": "tc_old",
            "tool_meta": {"success": True, "tool_name": "write_file"},
        })
        store.run_id = "run-new"
        store.append(iteration=0, kind="tool_call", payload={
            "step_id": "new", "tool_name": "write_file", "tool_input": {"path": "b.py", "content": "x"},
            "tool_call_id": "tc_new",
        })
        store.append(iteration=0, kind="tool_result", payload={
            "step_id": "new", "observation": "ok", "tool_call_id": "tc_new",
            "tool_meta": {"success": True, "tool_name": "write_file"},
        })
        guard = CheckpointGuard.from_events(store.all_events(), run_id="run-new")
        assert guard.is_completed("write_file", {"path": "b.py", "content": "x"}, "tc_new") is True
        # the earlier run's call is not "already done" for this run — and
        # without its own id nothing would be (W5: an operation is its id)
        assert guard.is_completed("write_file", {"path": "a.py", "content": "x"}, "tc_old") is False

    def test_fresh_run_has_an_empty_guard(self, tmp_path):
        from aicoder.agent_app_runner import AgentAppRunner

        assert AgentAppRunner._guard_for(type("C", (), {"root": str(tmp_path)})(), None).completed_count == 0


# ---------------------------------------------------------------------------
# User's uncommitted work is visible to the commit gate
# ---------------------------------------------------------------------------


class TestDirtyPaths:
    def test_staged_unstaged_and_untracked(self, tmp_path):
        h.init_git(tmp_path, {"a.py": "1\n", "b.py": "1\n", "c.py": "1\n"})
        (tmp_path / "a.py").write_text("2\n", encoding="utf-8")      # unstaged
        (tmp_path / "b.py").write_text("2\n", encoding="utf-8")      # staged
        h.git(tmp_path, "add", "b.py")
        (tmp_path / "d.py").write_text("new\n", encoding="utf-8")    # untracked
        repo = GitRepoFor(tmp_path)
        assert repo.dirty_paths() == {"a.py", "b.py", "d.py"}

    def test_clean_tree_and_subdirectories(self, tmp_path):
        h.init_git(tmp_path, {"pkg/a.py": "1\n"})
        assert GitRepoFor(tmp_path).dirty_paths() == set()
        (tmp_path / "pkg" / "a.py").write_text("2\n", encoding="utf-8")
        (tmp_path / "pkg" / "new.py").write_text("x\n", encoding="utf-8")
        assert GitRepoFor(tmp_path).dirty_paths() == {"pkg/a.py", "pkg/new.py"}


def GitRepoFor(root):
    from aicoder.repo import GitRepo
    from aicoder.tests.conftest import MockIO
    return GitRepo(MockIO(), fnames=[str(root)])


# ---------------------------------------------------------------------------
# Cancellation plumbing
# ---------------------------------------------------------------------------


class TestRpcCancelFlag:
    def test_cancel_generation_sets_the_flag(self):
        from aicoder.rpc_io import JsonRpcIO
        io = JsonRpcIO()
        io._notify = MagicMock()
        assert io.cancel_requested is False
        io._handle_request("cancel/generation", {}, "req-1")
        assert io.cancel_requested is True
        io._notify.assert_called_with("generation_cancelled", {})

    def test_graph_nodes_stop_at_the_next_safe_point(self, tmp_path):
        from aicoder.exceptions import RunCancelled
        from aicoder.graph.nodes import _raise_if_cancelled
        coder = h.make_coder(tmp_path, [])
        _raise_if_cancelled(coder)                       # no flag -> fine
        coder.io.cancel_requested = True
        with pytest.raises(RunCancelled):
            _raise_if_cancelled(coder)
        _raise_if_cancelled(SimpleNamespace(io=object()))  # IO without the flag
