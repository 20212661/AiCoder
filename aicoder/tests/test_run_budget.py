"""W4 / H10 — the run budget; acceptance cases W4-1 and W4-2 (docs/stages/W4.md).

Three layers:

* ``RunBudget`` / ``BudgetTracker`` as pure units, on a fake clock;
* the real runtime with only the model scripted: each cap holds whatever the
  model asks for on the other side of it, the stop is ``budget_exhausted``
  with a reason that names the dimension, and the terminal event is written
  exactly once;
* usage: a retry is a billed request, missing data is ``unknown`` (never a
  real 0), and replayed events are counted once.
"""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from aicoder.harness import budget as budget_module
from aicoder.harness.budget import (
    HARD_CEILINGS,
    STEPS_PER_LOOP,
    BudgetTracker,
    FakeClock,
    RunBudget,
    recursion_limit_for,
)
from aicoder.harness.result import RunResult, Usage
from aicoder.observability.trace import summarize
from aicoder.tests import run_harness as h

X = "def add(a, b):\n    return a + b\n"
Y = "def add(a, b):\n    return a - b\n"
BROKEN = (
    "def add(a, b):\n    return a + (\n",
    "def add(a, b):\n    return a + *\n",
)
SEARCH = "needle"


def reads_dir(tmp_path, name, n=4):
    root = tmp_path / name
    root.mkdir()
    for i in range(n):
        (root / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    return root


def reads(n):
    return [f"Reading {i}.\n" + h.read(f"f{i}.txt") for i in range(n)]


def searches(n):
    call = h.search(SEARCH)
    return [f"Looking {i}.\n{call}" for i in range(n)]


def one_terminal(root, status=None):
    """Exactly one ``run_finished`` in the session, with *status* when given."""
    events = h.finished(root)
    assert len(events) == 1, f"terminal events: {[e['payload']['status'] for e in events]}"
    if status is not None:
        assert events[0]["payload"]["status"] == status
    return events[0]["payload"]


def kinds(root):
    return [e["kind"] for e in h.events(root)]


def events_of(root, kind):
    return [e["payload"] for e in h.events(root) if e["kind"] == kind]


def last_user_text(messages):
    return next(m["content"] for m in reversed(messages) if m.get("role") == "user")


# ---------------------------------------------------------------------------
# RunBudget — the settings
# ---------------------------------------------------------------------------


class TestRunBudget:
    def test_defaults_leave_room_for_the_repair_policy(self):
        b = RunBudget()
        # W3's policy is two repairs after the first failed version plus one
        # "change it" reminder; the tightest script for that is 8 model calls
        assert b.max_model_calls >= 8
        assert b.max_tool_calls >= b.max_model_calls
        assert b.max_seconds and b.max_seconds > 0
        assert b.max_repairs >= 1
        assert b.max_stall_repeats == 0 or b.stall_warn_at < b.max_stall_repeats

    def test_round_trip_and_unknown_keys(self):
        b = RunBudget(max_model_calls=2, max_tool_calls=1, max_repairs=0, max_seconds=10.5,
                      max_stall_repeats=5, stall_warn_at=3)
        assert RunBudget.from_dict({**b.to_dict(), "typo": 1}) == b
        assert b.to_dict()["max_seconds"] == 10.5

    def test_none_means_not_configured_but_a_ceiling_remains(self):
        b = RunBudget(max_model_calls=None, max_tool_calls=None, max_seconds=None)
        assert b.model_calls_limit == HARD_CEILINGS["max_model_calls"]
        assert b.tool_calls_limit == HARD_CEILINGS["max_tool_calls"]
        assert b.seconds_limit == HARD_CEILINGS["max_seconds"]
        assert b.effective()["max_model_calls"] == HARD_CEILINGS["max_model_calls"]

    @pytest.mark.parametrize("bad", [
        {"max_model_calls": 0}, {"max_tool_calls": -1}, {"max_seconds": 0}, {"max_repairs": -1},
        {"max_stall_repeats": 1}, {"max_stall_repeats": 2}, {"max_stall_repeats": 4, "stall_warn_at": 4},
        {"max_stall_repeats": 4, "stall_warn_at": 1},
    ])
    def test_values_that_cannot_work_are_rejected(self, bad):
        """A notice has to come before the stop, and a first occurrence is
        not a repeat — so the stop needs at least three identical rounds."""
        with pytest.raises(ValueError):
            RunBudget(**bad)

    def test_recursion_limit_covers_every_loop(self):
        for calls in (1, 5, 40, 200):
            assert recursion_limit_for(calls) >= 2 + STEPS_PER_LOOP * calls


# ---------------------------------------------------------------------------
# BudgetTracker — pure accounting on a fake clock
# ---------------------------------------------------------------------------


def tracker(**limits):
    clock = FakeClock(start=1000.0)
    return clock, BudgetTracker(RunBudget(**limits), clock=clock.monotonic)


class TestBudgetTracker:
    def test_reserve_refuses_at_the_limit_and_names_the_dimension(self):
        _, t = tracker(max_model_calls=2)
        assert t.reserve("model_calls") and t.reserve("model_calls")
        assert not t.reserve("model_calls"), "the third call must be refused before it happens"
        assert (t.model_calls, t.stopped) == (2, "model_calls")
        assert t.check("tool_calls") == "model_calls", "once stopped, nothing else runs"

    def test_time_is_checked_in_every_dimension(self):
        clock, t = tracker(max_seconds=10)
        clock.advance(9)
        assert t.check("model_calls") == ""
        clock.advance(2)
        assert t.check("model_calls") == "time"
        assert not t.reserve("model_calls") and t.model_calls == 0
        assert t.stopped == "time"

    def test_time_spent_waiting_for_the_user_does_not_count(self):
        clock, t = tracker(max_seconds=10)
        with t.paused():
            clock.advance(600)
        assert t.elapsed == 0
        clock.advance(5)
        assert t.check("tool_calls") == ""

    def test_identical_no_progress_rounds_warn_then_stop(self):
        _, t = tracker()
        assert t.observe_round("a", workspace_changed=False, action="x") == "ok"
        assert t.observe_round("a", workspace_changed=False, action="x") == "warn"
        assert t.observe_round("a", workspace_changed=False, action="x") == "stalled"
        assert t.stopped == "stalled" and t.stall_action == "x"

    def test_progress_or_a_different_action_resets_the_count(self):
        _, t = tracker()
        t.observe_round("a", workspace_changed=False, action="x")
        assert t.observe_round("a", workspace_changed=False, action="x") == "warn"
        # the same action, but this time the workspace changed: progress, not a repeat
        assert t.observe_round("a", workspace_changed=True, action="x") == "ok"
        assert t.observe_round("a", workspace_changed=False, action="x") == "ok"
        assert t.observe_round("a", workspace_changed=False, action="x") == "warn"

        _, t = tracker()
        t.observe_round("a", workspace_changed=False, action="x")
        t.observe_round("a", workspace_changed=False, action="x")
        assert t.observe_round("b", workspace_changed=False, action="y") == "ok"

    def test_stall_detection_can_be_switched_off(self):
        _, t = tracker(max_stall_repeats=0)
        for _ in range(10):
            assert t.observe_round("a", workspace_changed=False, action="x") == "ok"
        assert t.stopped == ""

    def test_every_reservation_and_stop_is_recorded(self):
        seen = []
        t = BudgetTracker(RunBudget(max_model_calls=1),
                             emit=lambda kind, payload, iteration=0: seen.append(kind))
        assert t.reserve("model_calls") and not t.reserve("model_calls")
        assert seen == ["budget_updated", "budget_exhausted"]

    def test_snapshot_says_what_was_used_and_what_is_left(self):
        clock, t = tracker(max_model_calls=4, max_tool_calls=10, max_seconds=100)
        clock.advance(30)
        t.reserve("model_calls")
        t.note_repairs(1)
        snap = t.snapshot()
        assert snap["limits"]["max_model_calls"] == 4
        assert snap["used"] == {"model_calls": 1, "tool_calls": 0, "repairs": 1, "seconds": 30.0}
        assert snap["remaining"]["model_calls"] == 3
        assert snap["stopped"] == ""


# ---------------------------------------------------------------------------
# W4-1  the caps hold, the stop is budget_exhausted, terminal exactly once
# ---------------------------------------------------------------------------


class TestW4_1_EveryCapHolds:
    def test_model_cap_2_while_the_model_keeps_requesting_calls(self, tmp_path):
        root = reads_dir(tmp_path, "cap-2")
        coder = h.make_coder(root, reads(4))
        requests = h.recording_cot(coder)

        result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=2))

        assert len(requests) == 2, "the model must not be asked a third time"
        assert (result.status, result.finish_reason) == ("budget_exhausted", "loops_exhausted")
        assert "2/2" in result.reason
        assert result.budget["stopped"] == "model_calls"
        assert result.budget["used"]["model_calls"] == 2
        one_terminal(root, "budget_exhausted")

    def test_a_reminder_cannot_buy_a_call_past_the_cap(self, tmp_path):
        """The baseline ran 6/5 here: "Done." with nothing changed earned the
        judge's one reminder, and the reminder earned a sixth model call."""
        root = reads_dir(tmp_path, "cap-reminder", 5)
        coder = h.make_coder(root, reads(4) + ["Done.", h.read("f4.txt")])
        requests = h.recording_cot(coder)

        result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=5))

        assert len(requests) == 5
        assert (result.status, result.finish_reason) == ("budget_exhausted", "loops_exhausted")
        one_terminal(root, "budget_exhausted")

    def test_tool_cap_1(self, tmp_path):
        root = reads_dir(tmp_path, "cap-tool")
        coder = h.make_coder(root, reads(4))
        requests = h.recording_cot(coder)

        result = h.run(coder, "read every file", budget=RunBudget(max_tool_calls=1))

        assert len(requests) == 2, "the model is asked again — the model budget is not spent"
        assert result.usage.tool_calls == 1
        assert (result.status, result.finish_reason) == ("budget_exhausted", "tool_calls_exhausted")
        assert result.budget["stopped"] == "tool_calls"
        one_terminal(root, "budget_exhausted")

    def test_time_runs_out_on_a_fake_clock(self, tmp_path, monkeypatch):
        root = reads_dir(tmp_path, "cap-time")
        clock = FakeClock(start=1000.0)
        monkeypatch.setattr(budget_module, "monotonic", clock.monotonic)
        coder = h.make_coder(root, reads(4))
        inner = coder.main_model.send_completion

        def slow(messages, stream=False):
            clock.advance(6.0)  # every model call takes six seconds
            return inner(messages, stream=stream)

        coder.main_model.send_completion = slow
        requests = h.recording_cot(coder)

        result = h.run(coder, "read every file", budget=RunBudget(max_seconds=10))

        assert len(requests) == 2, "12 s of model time is all the 10 s budget buys"
        assert (result.status, result.finish_reason) == ("budget_exhausted", "time_exhausted")
        assert result.budget["used"]["seconds"] >= 10
        one_terminal(root, "budget_exhausted")

    def test_approval_wait_does_not_use_up_the_time_budget(self, tmp_path, monkeypatch):
        root = tmp_path / "cap-approval"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        clock = FakeClock(start=1000.0)
        monkeypatch.setattr(budget_module, "monotonic", clock.monotonic)
        coder = h.make_coder(root, ["Writing.\n" + h.write("calc.py", Y), "Done."], confirm=[True])
        io = coder.io
        inner = io.request_structured_approval

        def slow_approval(kind, desc, preview):
            clock.advance(600.0)  # the user went for coffee
            return inner(kind, desc, preview)

        io.request_structured_approval = slow_approval

        result = h.run(coder, "change calc.py", budget=RunBudget(max_seconds=300))

        assert result.status == "succeeded", result.reason
        assert result.budget["used"]["seconds"] < 300

    def test_a_call_the_tool_cap_refuses_still_gets_its_result_message(self, tmp_path, monkeypatch):
        """Function Calling providers reject an assistant ``tool_calls`` message
        that has no result.  A refused call is a result: "not executed"."""
        import litellm

        from aicoder.agent_step_store import AgentStepStore
        from aicoder.graph.nodes import execute_tool_node, observe_tool_result
        from aicoder.graph.state import register_coder, unregister_coder
        from aicoder.harness.result import RunContext
        from aicoder.runners import (
            register_run,
            register_runner,
            unregister_run,
            unregister_runner,
        )
        from aicoder.runners.function_calling_agent_runner import FunctionCallingAgentRunner
        from aicoder.tests import run_harness

        root = reads_dir(tmp_path, "cap-fc")
        run_id = "run-test-tool-cap"
        coder = h.make_coder(root, [], session="sess-fc-cap")
        monkeypatch.setattr(litellm, "completion", run_harness.ScriptedFC([]))
        runner = FunctionCallingAgentRunner(
            coder=coder, session_id="sess-fc-cap", mode="act",
            tool_registry=coder.tool_registry, step_store=AgentStepStore(session_id="sess-fc-cap"),
        )
        register_run(RunContext(run_id=run_id, session_id="sess-fc-cap", task_id="t",
                                budget=BudgetTracker(RunBudget(max_tool_calls=1))))
        register_runner(run_id, runner)
        register_coder(run_id, coder)
        calls = [{"name": "read_file", "params": {"path": f"f{i}.txt"}, "tool_call_id": f"c{i}"}
                 for i in range(3)]
        state = {
            "session_id": "sess-fc-cap", "run_id": run_id, "root": str(root), "mode": "act",
            "loop_count": 0, "pending_tool_calls": calls, "tool_observations": [], "messages": [],
        }
        try:
            out = execute_tool_node(state)
            observations = out["tool_observations"]
            assert [o["success"] for o in observations] == [True, False, False]
            assert [o["tool_call_id"] for o in observations] == ["c0", "c1", "c2"]
            assert all(o["error_type"] == "budget_exhausted" for o in observations[1:])
            assert out["budget_stop"] == "tool_calls"

            shown = observe_tool_result({**state, **out})["messages"]
        finally:
            unregister_runner(run_id)
            unregister_coder(run_id)
            unregister_run(run_id)
        assert [m["tool_call_id"] for m in shown if m["role"] == "tool"] == ["c0", "c1", "c2"]

    def test_a_bigger_budget_is_not_cut_by_the_graph_step_limit(self, tmp_path, monkeypatch):
        from langgraph.graph.state import CompiledStateGraph

        root = reads_dir(tmp_path, "cap-langgraph", 40)
        coder = h.make_coder(root, reads(40))
        seen = []
        real_invoke = CompiledStateGraph.invoke

        def spy(self, state, config=None, *a, **kw):
            seen.append(config)
            return real_invoke(self, state, config, *a, **kw)

        monkeypatch.setattr(CompiledStateGraph, "invoke", spy)
        result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=40))

        assert result.usage.model_calls == 40
        assert (result.status, result.finish_reason) == ("budget_exhausted", "loops_exhausted")
        assert seen and all((c or {}).get("recursion_limit", 0) >= recursion_limit_for(40) for c in seen)
        one_terminal(root, "budget_exhausted")

    def test_the_budget_is_recorded_with_the_run(self, tmp_path):
        root = reads_dir(tmp_path, "cap-recorded")
        coder = h.make_coder(root, reads(4))

        h.run(coder, "read every file", budget=RunBudget(max_model_calls=3, max_tool_calls=9))

        started = events_of(root, "run_started")[0]
        assert started["budget"]["max_model_calls"] == 3
        assert started["budget"]["max_tool_calls"] == 9
        updates = events_of(root, "budget_updated")
        assert len([u for u in updates if u.get("dimension") == "model_calls"]) == 3
        assert len([u for u in updates if u.get("dimension") == "tool_calls"]) == 3


class TestRepairBudgetIsASetting:
    def test_the_default_budget_lets_the_repair_policy_finish(self, tmp_path):
        """Two repairs after the first failed version: write, claim done, fix,
        claim done, fix, claim done — six model calls.  The old fixed cap of
        five cut this run off before the second repair could be verified."""
        root = tmp_path / "repair-default"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        script = []
        for content in (*BROKEN, X):
            script += [f"Changing.\n{h.write('calc.py', content)}", "Done."]
        coder = h.make_coder(root, script, confirm=[True] * 3)

        result = h.run(coder, "make add robust")

        assert (result.status, result.finish_reason) == ("succeeded", "checks_passed"), result.reason
        assert result.usage.model_calls == 6
        assert result.repair_rounds == 2

    def test_zero_repairs_ends_at_the_first_failure(self, tmp_path):
        root = tmp_path / "repair-zero"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        coder = h.make_coder(root, ["Breaking.\n" + h.write("calc.py", BROKEN[0]), "Done."], confirm=[True])

        result = h.run(coder, "break it", budget=RunBudget(max_repairs=0))

        assert (result.status, result.finish_reason) == ("failed", "checks_failed")
        assert "上限（0）" in result.reason
        assert result.usage.model_calls == 2

    def test_a_budget_on_the_coder_applies_to_every_run(self, tmp_path):
        root = reads_dir(tmp_path, "coder-budget")
        coder = h.make_coder(root, reads(4))
        coder.run_budget = RunBudget(max_model_calls=2)

        result = h.run(coder, "read every file")

        assert result.usage.model_calls == 2
        assert result.status == "budget_exhausted"

    def test_the_settings_file_is_where_the_budget_is_configured(self, tmp_path):
        import json

        from aicoder.config import Settings

        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"budget": {"max_model_calls": 3, "max_seconds": 120}}), encoding="utf-8")
        settings = Settings.model_validate(json.loads(path.read_text(encoding="utf-8")))
        budget = RunBudget.from_dict(settings.budget.model_dump(exclude_none=True))

        assert (budget.max_model_calls, budget.max_seconds) == (3, 120)
        assert budget.max_tool_calls == RunBudget().max_tool_calls, "what the file leaves out stays at the default"

    def test_the_budget_command_shows_and_changes_the_next_runs_budget(self, tmp_path):
        from aicoder.commands import Commands

        root = reads_dir(tmp_path, "budget-command")
        coder = h.make_coder(root, reads(4))
        coder.commands = Commands(coder.io, coder)

        coder.commands.run("/budget")
        assert any("max_model_calls" in line for line in coder.io.outputs)

        coder.commands.run("/budget max_model_calls=3 max_seconds=120")
        assert (coder.run_budget.max_model_calls, coder.run_budget.max_seconds) == (3, 120)

        coder.commands.run("/budget max_stall_repeats=2")  # a notice must come before the stop
        assert coder.io.errors and "not changed" in coder.io.errors[-1].lower()
        assert coder.run_budget.max_stall_repeats == RunBudget().max_stall_repeats

        result = h.run(coder, "read every file")
        assert result.usage.model_calls == 3 and result.status == "budget_exhausted"


# ---------------------------------------------------------------------------
# W4-2  no progress: a notice first, then a stop — and no false alarm
# ---------------------------------------------------------------------------


class TestW4_2_Stall:
    def test_identical_rounds_get_a_notice_then_stop_the_run(self, tmp_path):
        root = tmp_path / "stall-search"
        root.mkdir()
        (root / "a.txt").write_text(f"{SEARCH} here\n", encoding="utf-8")
        coder = h.make_coder(root, searches(6))
        h.register_params(coder, "search_files", ["path", "regex", "file_pattern"])
        requests = h.recording_cot(coder)

        result = h.run(coder, "find every needle", budget=RunBudget(max_model_calls=12))

        assert len(requests) == 3, "three identical rounds: ok, notice, stop"
        assert "repeat" in last_user_text(requests[2]).lower(), "the notice reaches the model first"
        assert (result.status, result.finish_reason) == ("budget_exhausted", "stalled")
        assert "search_files" in result.reason and "3" in result.reason
        assert result.budget["stall"]["repeats"] == 3
        assert len(events_of(root, "stall_warning")) == 1
        one_terminal(root, "budget_exhausted")

    def test_without_ripgrep_the_same_search_is_still_the_same_round(self, tmp_path):
        # The fallback search used to descend into `.aicoder/` — the run's own
        # event log, which grows with every round. No round then looked like the
        # one before, and a run that only searched was never stopped (Linux CI).
        from aicoder.tools.handlers.search_files_handler import SearchFilesHandler

        root = tmp_path / "stall-without-ripgrep"
        root.mkdir()
        (root / "a.txt").write_text(f"{SEARCH} here\n", encoding="utf-8")
        coder = h.make_coder(root, searches(6))
        h.register_params(coder, "search_files", ["path", "regex", "file_pattern"])
        requests = h.recording_cot(coder)

        with patch.object(SearchFilesHandler, "_search_rg", return_value=None):
            result = h.run(coder, "find every needle", budget=RunBudget(max_model_calls=12))

        assert len(requests) == 3, "ok, notice, stop — with the fallback search as with ripgrep"
        assert (result.status, result.finish_reason) == ("budget_exhausted", "stalled")

    def test_the_stop_point_is_the_setting(self, tmp_path):
        root = tmp_path / "stall-setting"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        same = h.write("calc.py", X)  # what is written is already on disk
        coder = h.make_coder(root, [f"Writing {i}.\n{same}" for i in range(8)], confirm=[True] * 8)

        result = h.run(coder, "change calc.py", budget=RunBudget(max_model_calls=12, max_stall_repeats=5))

        assert result.usage.model_calls == 5, "with the limit at 5: ok, notice, notice, notice, stop"
        assert (result.status, result.finish_reason) == ("budget_exhausted", "stalled")
        assert result.changed_files == {}, "nothing ever changed"

    def test_a_new_file_version_is_not_a_stall(self, tmp_path):
        """The same write six times, but between rounds the file changes on
        disk (the user edited it).  Round 3 then produces a new version —
        progress — and the count starts over instead of stopping the run."""
        root = tmp_path / "stall-version"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        same = h.write("calc.py", X)
        coder = h.make_coder(root, [f"Writing {i}.\n{same}" for i in range(6)], confirm=[True] * 6)
        inner = coder.main_model.send_completion

        def user_edits_between_rounds(messages, stream=False):
            out = inner(messages, stream=stream)
            if coder.main_model._call_idx == 3:  # after round 2, before round 3's write
                (root / "calc.py").write_text(Y, encoding="utf-8")
            return out

        coder.main_model.send_completion = user_edits_between_rounds
        requests = h.recording_cot(coder)

        result = h.run(coder, "change calc.py", budget=RunBudget(max_model_calls=12))

        assert len(requests) == 6, "without the reset the run would have stopped after round 3"
        assert (result.status, result.finish_reason) == ("budget_exhausted", "stalled")
        assert (root / "calc.py").read_text(encoding="utf-8") == X
        assert "calc.py" in result.changed_files, "round 3 was a real change"

    def test_rounds_that_keep_changing_files_are_never_a_stall(self, tmp_path):
        root = tmp_path / "stall-progress"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        script = []
        for i in range(6):
            script.append(f"Edit {i}.\n" + h.edit("calc.py", "return a + b", f"return a + b + {i}"))
            script.append(f"Back {i}.\n" + h.edit("calc.py", f"return a + b + {i}", "return a + b"))
        coder = h.make_coder(root, script, confirm=[True] * 12)

        result = h.run(coder, "change calc.py", budget=RunBudget(max_model_calls=20))

        assert result.budget["stall"]["repeats"] < 3
        assert result.finish_reason != "stalled"
        assert events_of(root, "stall_warning") == []


# ---------------------------------------------------------------------------
# Usage — retries are billed, missing data is unknown, replays count once
# ---------------------------------------------------------------------------


class TestUsage:
    def test_measured_estimated_and_unknown_are_three_different_things(self, tmp_path, monkeypatch):
        root = tmp_path / "quality"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")

        # measured: the provider reports usage
        coder = h.make_coder(root, [])
        h.use_function_calling(coder, monkeypatch, [("Hello.", [])])
        measured = h.run(coder, "say hello", expect_change=False).usage
        assert (measured.token_quality, measured.input_tokens, measured.output_tokens) == (
            "measured", 100, 20,
        )

        # estimated: the provider reported nothing, the size of the request is used
        coder = h.make_coder(root, ["Hello."])
        estimated = h.run(coder, "say hello", expect_change=False).usage
        assert estimated.token_quality == "estimated" and estimated.estimated
        assert estimated.input_tokens > 0

        # unknown: nothing to measure and nothing to estimate from
        assert Usage().token_quality == "unknown"
        assert RunResult.from_dict({"run_id": "r", "status": "succeeded"}).usage.input_tokens is None

    def test_every_request_failing_is_unknown_never_a_real_zero(self, tmp_path):
        root = tmp_path / "llm-down"
        root.mkdir()
        coder = h.make_coder(root, ["unused"])
        sent = []

        def boom(*_a, **_k):
            sent.append(1)
            raise RuntimeError("API down")

        coder.main_model.send_completion = boom
        coder.main_model.simple_send = boom

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("time.sleep", lambda _s: None)
            result = h.run(coder, "anything")

        assert len(sent) == 3, "three attempts were made"
        assert (result.status, result.finish_reason) == ("failed", "llm_error")
        usage = result.usage
        assert (usage.model_calls, usage.model_attempts) == (1, 3)
        assert usage.token_quality == "unknown"
        assert usage.input_tokens is None and usage.output_tokens is None
        assert usage.unknown_calls == 3
        assert "input_tokens" not in events_of(root, "model_call")[0]
        one_terminal(root, "failed")

    def test_a_retry_is_a_second_billed_request(self, tmp_path):
        root = tmp_path / "retry"
        root.mkdir()
        coder = h.make_coder(root, ["Hello."])
        inner = coder.main_model.send_completion
        sent = []

        def flaky(messages, stream=False):
            sent.append(1)
            if len(sent) == 1:
                raise RuntimeError("transient")
            return inner(messages, stream=stream)

        coder.main_model.send_completion = flaky
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("time.sleep", lambda _s: None)
            result = h.run(coder, "say hello", expect_change=False)

        assert result.status == "succeeded"
        assert len(sent) == 2
        assert (result.usage.model_calls, result.usage.model_attempts, result.usage.retries) == (1, 2, 1)
        assert result.usage.unknown_calls == 1, "the failed attempt's usage is unknown, not free"
        assert events_of(root, "model_call")[0]["attempts"] == 2

    def test_tool_calls_count_every_executed_call(self, tmp_path):
        """Three calls in ONE CoT response: all three run, all three are counted."""
        root = reads_dir(tmp_path, "count-tools", 3)
        coder = h.make_coder(root, ["All.\n" + "".join(h.read(f"f{i}.txt") for i in range(3)), "Done."])

        result = h.run(coder, "read them")

        assert result.usage.tool_calls == 3
        assert len(events_of(root, "tool_result")) == 3

    def test_replayed_events_are_counted_once(self):
        model = {"event_id": "m1", "kind": "model_call",
                 "payload": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01}}
        tool = {"event_id": "t1", "kind": "tool_result", "payload": {}}
        once = Usage.from_events([model, tool]).to_dict()
        twice = Usage.from_events([model, tool, model, tool]).to_dict()
        assert once == twice
        assert twice["tool_calls"] == 1

    def test_an_event_without_token_numbers_is_unknown(self):
        usage = Usage.from_events([{"event_id": "m", "kind": "model_call", "payload": {"model": "m"}}])
        assert (usage.token_quality, usage.input_tokens, usage.unknown_calls) == ("unknown", None, 1)
        summary = summarize([{"event_id": "m", "kind": "model_call", "payload": {"model": "m"}}])
        assert (summary.token_quality, summary.unknown_model_calls) == ("unknown", 1)

    def test_the_cli_prints_usage_and_never_a_fake_zero(self, tmp_path):
        root = tmp_path / "cli-usage"
        root.mkdir()
        (root / "calc.py").write_text(X, encoding="utf-8")
        coder = h.make_coder(root, ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"),
                                    "Done."], confirm=[True])

        h.run(coder, "fix calc.py")

        lines = [x for x in coder.io.outputs if x.startswith("usage:")]
        assert lines and "estimated" in lines[0] and "~" in lines[0]
        assert " 0 in" not in lines[0] and " 0 out" not in lines[0]

        unknown = Usage().to_dict()
        text = json.dumps(unknown)
        assert unknown["input_tokens"] is None and unknown["token_quality"] == "unknown", text
