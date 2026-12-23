"""W1 / H02 — unified change semantics.

A tool reports what it did as structured ``FileEffect`` values; one place
merges them into the run-level ledger.  These tests pin the contract that
``test_harness_e2e.py`` relies on:

  * paths are workspace-relative posix, whatever the model wrote
  * every write carries a before/after digest (the file *version*)
  * failed, rejected and byte-identical writes are NOT changes
  * retrieval hits (``meta.files``) and writes (``effects``) are separate
"""
from __future__ import annotations

import sys
from pathlib import Path

from aicoder.coders.touched_files import TouchedFiles
from aicoder.graph.nodes import execute_tool_node
from aicoder.graph.state import register_coder, unregister_coder
from aicoder.tests.conftest import make_graph_coder, make_mock_coder
from aicoder.tools.handlers.edit_file_handler import EditFileHandler
from aicoder.tools.handlers.find_symbol_handler import FindSymbolHandler
from aicoder.tools.handlers.run_shell_handler import RunShellHandler, _scope_level, _shell_effects
from aicoder.tools.handlers.write_file_handler import WriteFileHandler
from aicoder.tools.result import FileEffect, ToolCall, file_digest, relative_path, write_effect


def _run(handler, params, coder, name):
    call = ToolCall(name=name, params=params)
    return handler.execute(call, coder)


def _disk(path: Path) -> str:
    return file_digest(str(path))


# ---------------------------------------------------------------------------
# FileEffect / write_effect
# ---------------------------------------------------------------------------


class TestWriteEffect:
    def _write(self, tmp_path, content_before, content_after):
        target = tmp_path / "mod.py"
        if content_before is not None:
            target.write_text(content_before, encoding="utf-8")
        before = file_digest(str(target))
        target.write_text(content_after, encoding="utf-8")
        return write_effect("write_file", str(target), str(tmp_path), before, _disk(target))

    def test_new_file_is_created(self, tmp_path):
        effect = self._write(tmp_path, None, "x = 1\n")
        assert effect.action == "created"
        assert effect.before == "" and effect.after == _disk(tmp_path / "mod.py")

    def test_different_content_is_modified(self, tmp_path):
        effect = self._write(tmp_path, "x = 1\n", "x = 2\n")
        assert effect.action == "modified"
        assert effect.before != effect.after and effect.before

    def test_identical_content_is_unchanged(self, tmp_path):
        effect = self._write(tmp_path, "x = 1\n", "x = 1\n")
        assert effect.action == "unchanged"
        assert effect.before == effect.after
        assert effect.is_change is False

    def test_unreadable_write_is_an_error_not_a_change(self, tmp_path):
        target = tmp_path / "gone.py"
        try:
            write_effect("write_file", str(target), str(tmp_path), None, file_digest(str(target)))
        except OSError as exc:
            assert "cannot read back" in str(exc)
        else:
            raise AssertionError("a write that cannot be read back must not be reported")

    def test_dict_roundtrip(self):
        effect = FileEffect(action="modified", path="a/b.py", before="1", after="2", tool="edit_file")
        assert FileEffect.from_dict(effect.to_dict()) == effect
        assert FileEffect.from_dict({}).action == ""


class TestRelativePath:
    def test_mixed_spellings_unify(self, tmp_path):
        target = tmp_path / "pkg" / "mod.py"
        expected = "pkg/mod.py"
        assert relative_path(str(target), str(tmp_path)) == expected
        assert relative_path(str(target).replace("\\", "/"), str(tmp_path)) == expected

    def test_outside_root_falls_back_to_absolute_posix(self, tmp_path):
        other = tmp_path.parent / "elsewhere.py"
        rel = relative_path(str(other), str(tmp_path))
        # absolute: a drive on Windows, the root elsewhere — never a `..` form
        assert (":" in rel) if sys.platform == "win32" else rel.startswith("/"), rel
        assert "\\" not in rel


# ---------------------------------------------------------------------------
# Handlers report effects; nothing else records them
# ---------------------------------------------------------------------------


class TestWriteFileHandlerEffects:
    def test_created_effect_has_relative_path_and_digests(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        coder.touched = TouchedFiles()
        result = _run(WriteFileHandler(), {"path": "sub/new.py", "content": "x = 1\n"}, coder, "write_file")
        assert result.success
        [effect] = result.effects
        assert (effect.action, effect.path, effect.tool) == ("created", "sub/new.py", "write_file")
        assert effect.before == "" and effect.after == _disk(tmp_path / "sub" / "new.py")
        assert result.meta["files"] == [], "a write is not a retrieval hit"
        assert len(coder.touched) == 0, "handlers report; only graph/nodes.py merges"

    def test_identical_rewrite_is_unchanged(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        (tmp_path / "same.py").write_text("x = 1\n", encoding="utf-8")
        result = _run(WriteFileHandler(), {"path": "same.py", "content": "x = 1\n"}, coder, "write_file")
        assert result.success
        assert [e.action for e in result.effects] == ["unchanged"]
        assert "content unchanged" in result.output

    def test_failed_write_reports_no_effect(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        result = _run(WriteFileHandler(), {"path": "../../escape.py", "content": "x"}, coder, "write_file")
        assert not result.success
        assert result.effects == []


class TestEditFileHandlerEffects:
    def test_modified_effect(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        target = tmp_path / "calc.py"
        target.write_text("VALUE = 1\n", encoding="utf-8")
        before = _disk(target)
        result = _run(
            EditFileHandler(), {"path": "./calc.py", "search": "VALUE = 1", "replace": "VALUE = 2"},
            coder, "edit_file",
        )
        assert result.success
        [effect] = result.effects
        assert (effect.action, effect.path) == ("modified", "calc.py")
        assert effect.before == before and effect.after == _disk(target)

    def test_failed_edit_reports_no_effect(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        (tmp_path / "calc.py").write_text("VALUE = 1\n", encoding="utf-8")
        result = _run(
            EditFileHandler(), {"path": "calc.py", "search": "nope", "replace": "x"}, coder, "edit_file",
        )
        assert not result.success
        assert result.effects == []


class TestShellScopeIsMarkedUnknown:
    """Outside a run there is no journal, so no diff scan: a command that is
    not read-only reports the marker alone (the scan is W5's — see
    test_workspace_baseline.py)."""

    def test_read_only_command_has_no_effect(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        assert _shell_effects("git status", coder, _scope_level("git status", coder)) == []

    def test_other_commands_report_unknown_scope(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        [effect] = _shell_effects("pytest -q", coder, _scope_level("pytest -q", coder))
        assert effect.action == "unknown" and effect.path == ""
        assert effect.is_change is False

    def test_real_shell_result_carries_the_marker(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        result = _run(RunShellHandler(), {"command": "echo hi"}, coder, "run_shell")
        assert result.success
        assert [e.action for e in result.effects] == ["unknown"]
        result = _run(RunShellHandler(), {"command": "python --version"}, coder, "run_shell")
        assert result.success and result.effects == []


# ---------------------------------------------------------------------------
# TouchedFiles.apply_effects — the single merge point
# ---------------------------------------------------------------------------


class TestLedgerMerge:
    def test_only_real_changes_are_counted(self):
        ledger = TouchedFiles()
        created = FileEffect("created", "a.py", "", "v1", "write_file")
        same = FileEffect("unchanged", "a.py", "v1", "v1", "write_file")
        edited = FileEffect("modified", "a.py", "v1", "v2", "edit_file")
        assert ledger.apply_effects([created]) == 1
        assert ledger.apply_effects([same]) == 0
        assert ledger.apply_effects([edited]) == 1
        assert ledger.all() == ["a.py"]              # created is sticky
        assert ledger.created == {"a.py"}
        assert ledger.versions == {"a.py": "v2"}

    def test_same_version_again_is_not_new(self):
        ledger = TouchedFiles()
        v1 = [FileEffect("created", "a.py", "", "v1", "write_file")]
        v2 = [FileEffect("modified", "a.py", "v1", "v2", "edit_file")]
        back = [FileEffect("modified", "a.py", "v2", "v1", "edit_file")]
        assert [ledger.apply_effects(x) for x in (v1, v2, back, v2)] == [1, 1, 1, 1]

    def test_unknown_scope_is_pending_not_a_change(self):
        ledger = TouchedFiles()
        assert ledger.apply_effects([FileEffect("unknown", tool="run_shell")]) == 0
        assert len(ledger) == 0 and ledger.unresolved == 1
        assert "unknown-scope" in ledger.summary()
        ledger.clear()
        assert ledger.unresolved == 0 and ledger.versions == {}

    def test_no_effects_means_no_change(self):
        ledger = TouchedFiles()
        assert ledger.apply_effects([]) == 0
        assert ledger.apply_effects(None) == 0
        assert ledger.snapshot()["created"] == []


# ---------------------------------------------------------------------------
# graph: execute_tool_node merges effects once, retrieval hits stay separate
# ---------------------------------------------------------------------------


class TestExecuteToolNodeMerge:
    def test_write_is_merged_with_a_relative_path(self, tmp_path):
        coder = make_graph_coder(responses=[], root=str(tmp_path))   # real ToolExecutor
        coder.touched = TouchedFiles()
        coder.working_set = None
        register_coder("merge-session", coder)
        try:
            state = {
                "session_id": "merge-session",
                "loop_count": 0,
                "tool_observations": [],
                "pending_tool_calls": [
                    {"name": "write_file", "params": {"path": str(tmp_path / "w1.py"), "content": "x = 1\n"}},
                ],
            }
            result = execute_tool_node(state)
        finally:
            unregister_coder("merge-session")

        [obs] = result["tool_observations"]
        assert obs["files"] == []
        assert [e["path"] for e in obs["effects"]] == ["w1.py"], "absolute in, relative out"
        assert obs["effects"][0]["after"] == _disk(tmp_path / "w1.py")
        assert coder.touched.all() == ["w1.py"]

    def test_lookup_hit_is_not_a_change(self, tmp_path):
        coder = make_mock_coder(root=str(tmp_path))
        coder._symbol_index = None
        coder.touched = TouchedFiles()
        (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        hit = _run(FindSymbolHandler(), {"name": "add"}, coder, "find_symbol")
        assert hit.meta["files"] == ["calc.py"], "retrieval hits keep using meta.files"
        assert hit.effects == []
        assert coder.touched.apply_effects(hit.effects) == 0 and len(coder.touched) == 0
