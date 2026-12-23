"""Tests for verification types and policy — Phase 1."""
import pytest

from aicoder.verification.types import (
    VerificationTask,
    VerificationResult,
    VerificationRound,
    VerificationLevel,
    VerificationStatus,
)
from aicoder.verification.policy import (
    VerificationPolicy,
    get_verification_level,
    get_builtin_tasks,
    select_verification_tasks,
)


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


class TestVerificationTask:
    def test_to_dict_roundtrip(self):
        t = VerificationTask(
            task_id="lint", name="Lint", command="flake8 {files}",
            required=False, timeout_ms=60_000, level="standard",
        )
        d = t.to_dict()
        assert d["task_id"] == "lint"
        assert d["level"] == "standard"


class TestVerificationResult:
    def test_passed_ok(self):
        r = VerificationResult(task_id="t1", status="passed", exit_code=0)
        assert r.ok is True

    def test_failed_not_ok(self):
        r = VerificationResult(task_id="t1", status="failed", exit_code=1)
        assert r.ok is False

    def test_error_not_ok(self):
        r = VerificationResult(task_id="t1", status="error")
        assert r.ok is False

    def test_to_dict_from_dict_roundtrip(self):
        r = VerificationResult(
            task_id="t1", status="failed", exit_code=1,
            duration_ms=150, output_preview="E501 line too long",
        )
        d = r.to_dict()
        r2 = VerificationResult.from_dict(d)
        assert r2.task_id == r.task_id
        assert r2.status == r.status
        assert r2.exit_code == r.exit_code
        assert r2.duration_ms == r.duration_ms
        assert r2.output_preview == r.output_preview


class TestVerificationRound:
    def test_all_passed_true(self):
        round_ = VerificationRound(results=[
            VerificationResult(task_id="t1", status="passed"),
            VerificationResult(task_id="t2", status="passed"),
        ])
        assert round_.all_passed is True
        assert round_.pass_count == 2
        assert round_.fail_count == 0

    def test_all_passed_with_skips(self):
        round_ = VerificationRound(results=[
            VerificationResult(task_id="t1", status="passed"),
            VerificationResult(task_id="t2", status="skipped", required=False),
        ])
        assert round_.all_passed is True
        assert round_.skip_count == 1

    def test_skipped_required_task_is_not_a_pass(self):
        """A required check that did not run leaves no pass evidence (W1-4)."""
        round_ = VerificationRound(results=[
            VerificationResult(task_id="t1", status="passed"),
            VerificationResult(task_id="t2", status="skipped", reason="not_authorized"),
        ])
        assert round_.all_passed is False
        alone = VerificationRound(results=[
            VerificationResult(task_id="t2", status="skipped", reason="not_authorized"),
        ])
        assert alone.all_passed is False
        assert alone.pass_count == 0 and alone.executed == []

    def test_not_all_passed_with_failure(self):
        round_ = VerificationRound(results=[
            VerificationResult(task_id="t1", status="passed"),
            VerificationResult(task_id="t2", status="failed", exit_code=1),
        ])
        assert round_.all_passed is False
        assert round_.fail_count == 1

    def test_empty_round_passes(self):
        round_ = VerificationRound(results=[])
        assert round_.all_passed is True

    def test_error_count(self):
        round_ = VerificationRound(results=[
            VerificationResult(task_id="t1", status="error", error_message="timeout"),
            VerificationResult(task_id="t2", status="passed"),
        ])
        assert round_.error_count == 1

    def test_to_dict(self):
        round_ = VerificationRound(
            results=[VerificationResult(task_id="t1", status="passed")],
            triggered_by="edit_file",
        )
        d = round_.to_dict()
        assert d["triggered_by"] == "edit_file"
        assert len(d["results"]) == 1


# ---------------------------------------------------------------------------
# Policy: mode → level mapping
# ---------------------------------------------------------------------------


class TestGetVerificationLevel:
    def test_sniff_is_light(self):
        assert get_verification_level("sniff") == "light"

    def test_plan_is_light(self):
        assert get_verification_level("plan") == "light"

    def test_act_is_standard(self):
        assert get_verification_level("act") == "standard"

    def test_unknown_defaults_standard(self):
        assert get_verification_level("unknown") == "standard"


# ---------------------------------------------------------------------------
# Policy: VerificationPolicy
# ---------------------------------------------------------------------------


class TestVerificationPolicy:
    def test_default_uses_mode(self):
        p = VerificationPolicy()
        assert p.effective_level("act") == "standard"
        assert p.effective_level("sniff") == "light"

    def test_override_trumps_mode(self):
        p = VerificationPolicy(level_override="strict")
        assert p.effective_level("sniff") == "strict"
        assert p.effective_level("act") == "strict"

    def test_light_override(self):
        p = VerificationPolicy(level_override="light")
        assert p.effective_level("act") == "light"


# ---------------------------------------------------------------------------
# Policy: task selection
# ---------------------------------------------------------------------------


class TestSelectVerificationTasks:
    def test_act_mode_selects_standard_tasks(self):
        tasks = select_verification_tasks("act")
        task_ids = [t.task_id for t in tasks]
        # Standard level: syntax_check, import_check, lint, type_check and
        # the related tests (W3: the same level the planner gives them)
        assert "syntax_check" in task_ids
        assert "lint" in task_ids
        assert "type_check" in task_ids
        assert "test_subset" in task_ids
        # Not strict: a project's whole test suite waits for the end of the run
        assert "project_tests" not in task_ids

    def test_sniff_mode_selects_light_tasks(self):
        tasks = select_verification_tasks("sniff")
        task_ids = [t.task_id for t in tasks]
        # Light level: syntax_check, import_check
        assert "syntax_check" in task_ids
        assert "import_check" in task_ids
        assert "lint" not in task_ids

    def test_strict_override_selects_all(self):
        policy = VerificationPolicy(level_override="strict")
        tasks = select_verification_tasks("act", policy=policy)
        task_ids = [t.task_id for t in tasks]
        assert "test_subset" in task_ids
        assert "project_tests" in task_ids
        assert "syntax_check" in task_ids
        assert "lint" in task_ids

    def test_blocked_tasks_excluded(self):
        policy = VerificationPolicy(blocked_tasks=frozenset({"lint"}))
        tasks = select_verification_tasks("act", policy=policy)
        task_ids = [t.task_id for t in tasks]
        assert "lint" not in task_ids
        assert "syntax_check" in task_ids

    def test_allowed_tasks_filter(self):
        policy = VerificationPolicy(allowed_tasks=frozenset({"syntax_check"}))
        tasks = select_verification_tasks("act", policy=policy)
        task_ids = [t.task_id for t in tasks]
        assert task_ids == ["syntax_check"]

    def test_no_matching_files_returns_empty(self):
        tasks = select_verification_tasks(
            "act", changed_files=["readme.md", "image.png"],
        )
        assert tasks == []

    def test_python_files_trigger_tasks(self):
        tasks = select_verification_tasks(
            "act", changed_files=["main.py"],
        )
        assert len(tasks) > 0

    def test_js_files_trigger_tasks(self):
        tasks = select_verification_tasks(
            "act", changed_files=["app.js"],
        )
        assert len(tasks) > 0

    def test_extra_tasks_included(self):
        extra = VerificationTask(
            task_id="custom", name="Custom", command="echo ok", level="light",
        )
        tasks = select_verification_tasks("sniff", extra_tasks=[extra])
        task_ids = [t.task_id for t in tasks]
        assert "custom" in task_ids

    def test_extra_tasks_filtered_by_level(self):
        extra = VerificationTask(
            task_id="heavy", name="Heavy", command="pytest", level="strict",
        )
        tasks = select_verification_tasks("sniff", extra_tasks=[extra])
        task_ids = [t.task_id for t in tasks]
        assert "heavy" not in task_ids

    def test_none_changed_files_selects_tasks(self):
        """When changed_files is None, tasks should still be selected."""
        tasks = select_verification_tasks("act", changed_files=None)
        assert len(tasks) > 0


# ---------------------------------------------------------------------------
# Builtin tasks
# ---------------------------------------------------------------------------


class TestBuiltinTasks:
    def test_builtin_tasks_exist(self):
        tasks = get_builtin_tasks()
        assert len(tasks) >= 3
        ids = [t.task_id for t in tasks]
        assert "syntax_check" in ids
        assert "lint" in ids

    def test_builtin_tasks_have_valid_levels(self):
        for t in get_builtin_tasks():
            assert t.level in ("light", "standard", "strict")

    def test_builtin_levels_match_the_planner(self, tmp_path):
        """W3 / H07: one level per task, whichever module asks."""
        from aicoder.verification.planner import STAGES, plan_verification_tasks

        planned = {t.task_id: t.level for t in plan_verification_tasks(["mod.py"], root=str(tmp_path), mode="act")}
        builtin = {t.task_id: t.level for t in get_builtin_tasks()}
        assert all(builtin[task_id] == level for task_id, level in planned.items() if task_id in builtin)
        assert builtin["project_tests"] == STAGES["final"] == "strict"

    def test_trigger_extensions_including_tsx_and_jsx(self):
        policy = VerificationPolicy()
        assert {".tsx", ".jsx", ".ts", ".py"} <= policy.file_trigger_patterns
        tasks = select_verification_tasks("act", changed_files=["aicoder-tui/src/App.tsx"])
        assert tasks, "a .tsx edit triggers verification (it did not before W3)"
