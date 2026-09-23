"""Tests for context.working_set — activity tracking and decay scoring.

Uses relative paths only: WorkingSet with an empty root normalizes paths
without relativizing them, so no absolute-path literals are needed here.
"""
from aicoder.context.working_set import (
    KIND_WEIGHTS,
    WorkingSet,
    record_tool_event,
)


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_ws():
    clock = FakeClock()
    return WorkingSet(root="", clock=clock), clock


class TestRecordingAndScoring:
    def test_untracked_file_scores_zero(self):
        ws, _ = make_ws()
        assert ws.score("other.py") == 0.0

    def test_kind_weights_follow_spec(self):
        assert KIND_WEIGHTS["explicit"] == 100.0
        assert KIND_WEIGHTS["write"] == 50.0
        assert KIND_WEIGHTS["read"] == 30.0
        assert KIND_WEIGHTS["search"] == 10.0

    def test_fresh_event_scores_full_weight(self):
        ws, _ = make_ws()
        ws.record("a.py", "read")
        assert ws.score("a.py") == 30.0

    def test_stronger_event_wins_for_same_file(self):
        ws, _ = make_ws()
        ws.record("a.py", "read")
        ws.record("a.py", "write")
        assert ws.score("a.py") == 50.0

    def test_score_decays_with_half_life(self):
        ws, clock = make_ws()
        ws.record("a.py", "read")
        clock.advance(15 * 60)  # one half-life
        assert abs(ws.score("a.py") - 15.0) < 0.001

    def test_stale_replay_does_not_reset_recency(self):
        ws, clock = make_ws()
        ws.record("a.py", "read")
        clock.advance(60)
        # Fresh event at t+60 restores the full score...
        ws.record("a.py", "read")
        assert abs(ws.score("a.py") - 30.0) < 0.001
        # ...and replaying the older timestamp afterwards must not win.
        ws.record("a.py", "read", ts=1000.0)
        assert abs(ws.score("a.py") - 30.0) < 0.001

    def test_backslashes_normalized_to_forward_slashes(self):
        ws, _ = make_ws()
        ws.record("sub" + "\\" + "mod.py", "read")
        assert ws.score("sub/mod.py") == 30.0

    def test_unknown_kind_ignored(self):
        ws, _ = make_ws()
        ws.record("a.py", "nonsense")
        assert ws.known_paths() == set()

    def test_top_orders_by_score_then_path(self):
        ws, _ = make_ws()
        ws.record("z.py", "read")
        ws.record("a.py", "read")
        ws.record("b.py", "write")
        top = ws.top(n=3)
        assert [e.path for e in top] == ["b.py", "a.py", "z.py"]
        assert top[0].reasons == ["write"]

    def test_top_excludes_given_paths(self):
        ws, _ = make_ws()
        ws.record("a.py", "write")
        ws.record("b.py", "write")
        top = ws.top(n=10, exclude={"a.py"})
        assert [e.path for e in top] == ["b.py"]


class TestRecordToolEvent:
    def test_read_file_records_read(self):
        ws, _ = make_ws()
        record_tool_event(ws, "read_file", {"path": "a.py"}, [])
        assert ws.score("a.py") == 30.0

    def test_edit_file_records_write(self):
        ws, _ = make_ws()
        record_tool_event(ws, "edit_file", {"path": "a.py"}, [])
        assert ws.score("a.py") == 50.0

    def test_write_file_records_write(self):
        ws, _ = make_ws()
        record_tool_event(ws, "write_file", {"path": "a.py"}, [])
        assert ws.score("a.py") == 50.0

    def test_search_scope_records_search(self):
        ws, _ = make_ws()
        record_tool_event(ws, "search_files", {"path": "pkg"}, [])
        assert ws.score("pkg") == 10.0

    def test_result_files_recorded_as_search(self):
        ws, _ = make_ws()
        record_tool_event(ws, "edit_file", {"path": "a.py"}, ["b.py"])
        assert ws.score("b.py") == 10.0

    def test_none_working_set_is_noop(self):
        record_tool_event(None, "read_file", {"path": "a.py"}, [])


class TestRepoRankerIntegration:
    def test_working_set_tier_scores_between_focused_and_edited(self):
        from aicoder.context.repo_ranker import (
            _SCORE_FOCUSED,
            _SCORE_RECENTLY_EDITED,
            _score_file,
        )

        score, reason = _score_file(
            "pkg/mod.py", focused=set(), working={"pkg/mod.py": 1.0},
            recently_edited=set(), search_hits=set(), mode="act",
        )
        assert reason == "working_set"
        assert _SCORE_RECENTLY_EDITED < score <= _SCORE_FOCUSED
        assert score == 1.0  # full-strength working set reaches focused level

    def test_focused_still_wins_over_working_set(self):
        from aicoder.context.repo_ranker import _score_file

        score, reason = _score_file(
            "a.py", focused={"a.py"}, working={"a.py": 1.0},
            recently_edited=set(), search_hits=set(), mode="act",
        )
        assert reason == "focused"

    def test_rank_repo_files_uses_working_set(self, tmp_path):
        from unittest.mock import MagicMock

        from aicoder.context.repo_ranker import rank_repo_files

        ws = WorkingSet(root=str(tmp_path))
        core = tmp_path / "core.py"
        other = tmp_path / "other.py"
        core.write_text("x = 1\n")
        other.write_text("y = 2\n")
        ws.record(str(core), "write")

        coder = MagicMock()
        coder.root = str(tmp_path)
        coder.abs_fnames = set()
        coder.abs_read_only_fnames = set()
        coder.repo = None
        coder.working_set = ws

        hints = rank_repo_files(coder, "act")
        by_path = {h.path: h for h in hints}
        assert by_path["core.py"].reason == "working_set"
        assert by_path["core.py"].score > by_path["other.py"].score
