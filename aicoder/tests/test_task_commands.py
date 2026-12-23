"""W5 / H15 — the task commands: list, diff and resume (docs/stages/W5.md).

A task is known from the session logs of one workspace, whatever session it
ran in — a restart makes a new session, the interrupted task stays in the old
one.  Listing and diffing read; only ``/resume-task`` runs anything, and it
is the explicit command, never a plain message.
"""
import json

import pytest

from aicoder.commands import Commands
from aicoder.recovery import tasks as T
from aicoder.tests import run_harness as h
from aicoder.tests import w5_harness as w


def two_tasks(tmp):
    """One workspace with a finished task and an interrupted one."""
    root = w.workspace(tmp, "ws", {"log.py": w.LOG, "calc.py": "def add(a, b):\n    return a + b\n"})
    h.run(h.make_coder(root, ["Hello."], session="s-done"), "say hello", expect_change=False)  # answered, no change asked
    crashed = w.crash_in(root, "append", "after_write", session="s-crash")
    assert crashed.exit_code == w.HARD_EXIT, crashed.stderr
    return root, crashed


class TestListTasks:
    def test_finished_and_interrupted_across_sessions(self, tmp_path):
        root, crashed = two_tasks(tmp_path)
        tasks = T.list_tasks(str(root))
        assert [t.status for t in tasks] == ["interrupted", "succeeded"]      # newest first
        interrupted, done = tasks
        assert (interrupted.session_id, interrupted.goal) == ("s-crash", "add g() to log.py")
        assert interrupted.run_id == crashed.run_id and interrupted.open_ops == 1
        assert (done.session_id, done.finish_reason) == ("s-done", "answered")
        assert [t.run_id for t in T.find_interrupted(str(root))] == [crashed.run_id]

    def test_only_this_workspace(self, tmp_path):
        root, _ = two_tasks(tmp_path)
        other = w.workspace(tmp_path, "other", {"a.py": "x = 1\n"})
        h.run(h.make_coder(other, ["Hi."], session="s-elsewhere"), "say hi")
        assert {t.session_id for t in T.list_tasks(str(root))} == {"s-done", "s-crash"}

    def test_a_run_that_is_still_alive_elsewhere_is_not_interrupted(self, tmp_path, monkeypatch):
        root, _ = two_tasks(tmp_path)
        monkeypatch.setattr(T, "pid_alive", lambda pid: True)
        assert T.find_interrupted(str(root)) == []
        assert [t.status for t in T.list_tasks(str(root))] == ["running", "succeeded"]

    def test_slash_tasks(self, tmp_path):
        root, crashed = two_tasks(tmp_path)
        coder, io = w.fresh(root, "s-new", ["x"])
        coder.commands = Commands(io, coder)
        coder.commands.run("/tasks")
        lines = w.lines_of(io)
        assert any("interrupted" in line and "add g() to log.py" in line for line in lines)
        assert any("succeeded" in line and "say hello" in line for line in lines)
        assert any(f"/resume-task {crashed.run_id}" in line for line in lines)
        assert not h.finished(root, "s-crash")              # listing writes nothing

    def test_cli(self, tmp_path, capsys):
        from aicoder.main import main

        root, crashed = two_tasks(tmp_path)
        assert main(["tasks", "--root", str(root)]) == 0
        out = capsys.readouterr().out
        assert "interrupted" in out and "add g() to log.py" in out and crashed.run_id in out
        assert main(["tasks", "--root", str(tmp_path / "nowhere")]) == 1
        assert "no task" in capsys.readouterr().out.lower()


class TestTaskDiff:
    def test_recorded_against_what_is_on_disk(self, tmp_path):
        c = w.crash(tmp_path, "diff", "append", "before_checkpoint")
        coder, io = w.fresh(c.root, "s-new", ["x"])
        coder.commands = Commands(io, coder)
        coder.commands.run(f"/task-diff {c.run_id}")
        lines = "\n".join(w.lines_of(io))
        assert "log.py" in lines and w.short(c.digest("log.py")) in lines
        assert "as the run left it" in lines                  # on disk == recorded
        assert "def g()" in lines                              # and the live diff of that file
        assert "pending actions (0)" in lines

        (c.root / "log.py").write_text("changed by the user\n", encoding="utf-8", newline="")
        coder.commands.run(f"/task-diff {c.run_id}")
        assert "changed since" in "\n".join(w.lines_of(io))

    def test_an_unknown_id_says_so(self, tmp_path):
        c = w.crash(tmp_path, "diff2", "append", "after_write")
        coder, io = w.fresh(c.root, "s-new", ["x"])
        coder.commands = Commands(io, coder)
        coder.commands.run("/task-diff run-does-not-exist")
        assert any("no task" in line.lower() for line in w.lines_of(io))

    def test_a_different_workspace_is_refused(self, tmp_path):
        c = w.crash(tmp_path, "diff3", "append", "after_write")
        elsewhere = w.workspace(tmp_path, "elsewhere", {"a.py": "x = 1\n"})
        coder, io = w.fresh(elsewhere, "s-new", ["x"])
        coder.commands = Commands(io, coder)
        coder.commands.run(f"/task-diff {c.run_id}")
        assert any("workspace" in line.lower() for line in w.lines_of(io))
        assert any("root" in line for line in w.lines_of(io))


class TestResumeTaskCommand:
    def test_the_command_resumes_and_a_plain_message_does_not(self, tmp_path):
        c = w.crash(tmp_path, "cmd", "append", "after_write")
        coder, io = w.fresh(c.root, "s-new", ["Done."])
        coder.commands = Commands(io, coder)
        assert coder.commands.run("/resume-task") is None
        assert c.g_count() == 1
        assert any("verified by digest" in line and "not repeated" in line for line in w.lines_of(io))
        assert len(h.finished(c.root, c.session)) == 2       # the interrupted attempt closed, the new one finished

    def test_by_run_id_or_task_prefix(self, tmp_path):
        c = w.crash(tmp_path, "cmd2", "append", "after_write")
        coder, io = w.fresh(c.root, "s-new", ["Done."])
        coder.commands = Commands(io, coder)
        coder.commands.run(f"/resume-task {c.run_id}")
        assert c.g_count() == 1

        again = w.crash(tmp_path, "cmd3", "append", "after_write")
        coder, io = w.fresh(again.root, "s-new", ["Done."])
        coder.commands = Commands(io, coder)
        coder.commands.run(f"/resume-task {again.run_id[-6:]}")   # a unique tail is enough
        assert again.g_count() == 1

    def test_nothing_to_resume(self, tmp_path):
        root = w.workspace(tmp_path, "none", {"a.py": "x = 1\n"})
        coder, io = w.fresh(root, "s-new", ["Done."])
        coder.commands = Commands(io, coder)
        coder.commands.run("/resume-task")
        assert any("no interrupted task" in line.lower() for line in w.lines_of(io))

    def test_another_workspace_is_refused(self, tmp_path):
        c = w.crash(tmp_path, "cmd4", "append", "after_write")
        elsewhere = w.workspace(tmp_path, "elsewhere", {"a.py": "x = 1\n"})
        coder, io = w.fresh(elsewhere, "s-new", ["Done."])
        coder.commands = Commands(io, coder)
        coder.commands.run(f"/resume-task {c.run_id}")
        assert c.g_count() == 1                                # untouched: the write had landed
        assert not h.finished(c.root, c.session)               # and nothing was closed or run there
        assert any("workspace" in line.lower() for line in w.lines_of(io))


class TestNoticeOnAFreshStart:
    def test_the_first_turn_of_a_new_session_mentions_the_interrupted_task(self, tmp_path):
        root, crashed = two_tasks(tmp_path)
        result, io = w.plain_message(root, "s-new", "a new task")
        assert any("/resume-task" in line and crashed.run_id in line for line in w.lines_of(io))
        assert result.run_id != crashed.run_id
        assert not h.finished(root, "s-crash")                 # still open: a plain message closes nothing

    def test_a_clean_workspace_says_nothing(self, tmp_path):
        root = w.workspace(tmp_path, "clean", {"a.py": "x = 1\n"})
        _result, io = w.plain_message(root, "s-1", "hello")
        assert not w.about(io, "interrupted", "/resume-task")
