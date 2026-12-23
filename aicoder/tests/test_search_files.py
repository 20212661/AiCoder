"""The search tool's fallbacks (no ripgrep on the machine): what they search, what they leave alone.

Without ripgrep the search is `grep -r` or pure Python. They used to descend into `.aicoder/` —
the run's own event log, holding the conversation and every tool result — so a search fed the
run its own words, and as the log grew with each round the same search never gave the same
answer: no round looked like the one before, and the budget never saw a stall (Linux CI,
2026-12-24; with ripgrep, which skips hidden entries by default, it never showed).
"""
from __future__ import annotations

import shutil

import pytest

from aicoder.tools.handlers.search_files_handler import SKIP_DIRS, SearchFilesHandler


def workspace_with_own_state(tmp_path):
    """A workspace with one real hit, the agent's event log and a git file beside it."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calc.py").write_text(
        "def add(a, b):\n    # the needle, once\n    return a + b\n", encoding="utf-8",
    )
    events = tmp_path / ".aicoder" / "events"
    events.mkdir(parents=True)
    log = events / "sess.jsonl"
    log.write_text('{"kind": "user_message", "text": "find the needle"}\n', encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "COMMIT_EDITMSG").write_text("a needle in a commit message\n", encoding="utf-8")
    return log


def search_python(root):
    return SearchFilesHandler()._search_python(str(root), "needle", "", str(root))


class TestTheAgentsOwnStateIsNotSearched:
    def test_pure_python_finds_the_source_and_nothing_of_the_run(self, tmp_path):
        workspace_with_own_state(tmp_path)

        out = search_python(tmp_path)

        assert "calc.py" in out
        assert "Found 1 matches" in out
        assert ".aicoder" not in out
        assert "COMMIT_EDITMSG" not in out

    def test_pure_python_gives_the_same_answer_while_the_log_grows(self, tmp_path):
        log = workspace_with_own_state(tmp_path)
        first = search_python(tmp_path)

        # the run goes on: its log grows, with the hit and the question in it
        with log.open("a", encoding="utf-8") as f:
            for i in range(20):
                f.write(f'{{"kind": "tool_result", "iteration": {i}, "output": "calc.py: the needle"}}\n')

        assert search_python(tmp_path) == first

    @pytest.mark.skipif(shutil.which("grep") is None, reason="the grep fallback needs grep on the PATH")
    def test_grep_finds_the_source_and_nothing_of_the_run(self, tmp_path):
        workspace_with_own_state(tmp_path)

        out = SearchFilesHandler()._search_grep(str(tmp_path), "needle", "")

        assert out is not None and "Found 1 matches" in out
        assert ".aicoder" not in out
        assert "COMMIT_EDITMSG" not in out
        # grouped under its file: a Windows path's own colon (`C:\…`) is not the end of the path
        assert any(line.endswith("calc.py") for line in out.splitlines()), out


class TestWhatIsSkippedIsBelowTheWorkspace:
    def test_a_skipped_name_in_the_workspace_path_hides_nothing(self, tmp_path):
        # a workspace that itself sits in a `dist/` or `venv/` directory has files like any other
        for name in ("dist", "venv"):
            inside = tmp_path / name / "project"
            inside.mkdir(parents=True)
            (inside / "a.txt").write_text("needle\n", encoding="utf-8")

            out = SearchFilesHandler()._search_python(str(inside), "needle", "", str(inside))

            assert "a.txt" in out, name

    def test_the_own_state_is_among_the_skipped_directories(self):
        assert ".aicoder" in SKIP_DIRS
