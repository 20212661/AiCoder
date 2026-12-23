"""Tests for context.symbol_index — tree-sitter symbol navigation."""
import os

from aicoder.context.symbol_index import SymbolIndex

MOD_SOURCE = '\ndef alpha(x):\n    return x + 1\n\nclass Widget:\n    def method_one(self):\n        pass\n\ndef beta():\n    w = Widget()\n    return w.method_one()\n'

OTHER_SOURCE = "from pkg.mod import alpha\n\ndef gamma():\n    return alpha(2)\n"


def make_index(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "mod.py").write_text(MOD_SOURCE, encoding="utf-8")
    (pkg / "other.py").write_text(OTHER_SOURCE, encoding="utf-8")
    return SymbolIndex(root=str(tmp_path))


class TestFindSymbol:
    def test_finds_function_definition_with_line(self, tmp_path):
        idx = make_index(tmp_path)
        hits = idx.find_symbol("alpha")
        assert len(hits) == 1
        assert hits[0].file == "pkg/mod.py"
        assert hits[0].kind == "def"
        assert hits[0].line == 2

    def test_finds_class_and_method(self, tmp_path):
        idx = make_index(tmp_path)
        assert [h.name for h in idx.find_symbol("Widget")] == ["Widget"]
        assert [h.name for h in idx.find_symbol("method_one")] == ["method_one"]

    def test_exact_match_by_default(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_symbol("alph") == []

    def test_substring_match_opt_in(self, tmp_path):
        idx = make_index(tmp_path)
        names = [h.name for h in idx.find_symbol("meth", substring=True)]
        assert "method_one" in names

    def test_unknown_symbol_returns_empty(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_symbol("nonexistent") == []


class TestFindReferences:
    def test_call_site_found_as_reference(self, tmp_path):
        idx = make_index(tmp_path)
        hits = idx.find_references("alpha")
        files = {h.file for h in hits}
        assert "pkg/other.py" in files
        assert all(h.kind == "ref" for h in hits)

    def test_no_matches_returns_empty(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_references("nonexistent") == []


class TestFindImporters:
    def test_importer_file_found(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_importers("pkg.mod") == ["pkg/other.py"]

    def test_no_importers(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_importers("pkg.missing") == []


class TestIndexFreshness:
    def test_new_file_discovered_on_next_query(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_symbol("delta") == []
        (tmp_path / "pkg" / "extra.py").write_text(
            "def delta():\n    pass\n", encoding="utf-8"
        )
        assert [h.name for h in idx.find_symbol("delta")] == ["delta"]

    def test_changed_file_reparsed(self, tmp_path):
        idx = make_index(tmp_path)
        assert idx.find_symbol("renamed_fn") == []
        changed = tmp_path / "pkg" / "mod.py"
        changed.write_text(
            "def renamed_fn():\n    return 42\n", encoding="utf-8"
        )
        # Windows mtime granularity: a rewrite can land on the same tick as
        # the original write — force a strictly newer mtime so the freshness
        # check must reparse regardless of platform timer resolution.
        st = changed.stat()
        os.utime(changed, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        hits = idx.find_symbol("renamed_fn")
        assert len(hits) == 1
        assert hits[0].file == "pkg/mod.py"

    def test_stats_counts_indexed_files(self, tmp_path):
        idx = make_index(tmp_path)
        stats = idx.stats()
        assert stats["files_indexed"] >= 2


class TestHandlerIntegration:
    def _coder(self, tmp_path):
        from unittest.mock import MagicMock

        coder = MagicMock()
        coder.root = str(tmp_path)
        # MagicMock auto-creates attributes; pin to None so the handler
        # lazily builds a real SymbolIndex instead of using a mock.
        coder._symbol_index = None
        return coder

    def test_find_symbol_handler_returns_formatted_hits(self, tmp_path):
        from aicoder.tools.handlers.find_symbol_handler import FindSymbolHandler
        from aicoder.tools.result import ToolCall

        make_index(tmp_path)  # populate files
        handler = FindSymbolHandler()
        result = handler.execute(
            ToolCall(name="find_symbol", params={"name": "alpha"}), self._coder(tmp_path)
        )
        assert result.success
        assert "pkg/mod.py" in result.output
        assert "alpha" in result.output
        assert result.meta["files"] == ["pkg/mod.py"]

    def test_find_references_handler_returns_formatted_hits(self, tmp_path):
        from aicoder.tools.handlers.find_references_handler import FindReferencesHandler
        from aicoder.tools.result import ToolCall

        make_index(tmp_path)
        handler = FindReferencesHandler()
        result = handler.execute(
            ToolCall(name="find_references", params={"name": "alpha"}), self._coder(tmp_path)
        )
        assert result.success
        assert "pkg/other.py" in result.output

    def test_handlers_registered_in_mode_tool_sets(self):
        from aicoder.modes.config import ALL_TOOLS, READ_ONLY_TOOLS

        assert "find_symbol" in READ_ONLY_TOOLS
        assert "find_references" in READ_ONLY_TOOLS
        assert "find_symbol" in ALL_TOOLS
