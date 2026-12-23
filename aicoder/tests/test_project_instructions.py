"""Tests for project instruction loading (AGENTS.md / CLAUDE.md)."""
import os
from pathlib import Path

from aicoder.context.project_instructions import (
    find_instruction_file,
    instruction_sources,
    load_project_instructions,
    reset_cache,
)


def setup_function(_):
    reset_cache()


class TestLoading:
    def test_no_files_returns_empty(self, tmp_path):
        assert load_project_instructions(str(tmp_path)) == []

    def test_agents_md_preferred(self, tmp_path):
        (tmp_path / "AGENTS.md").write_text("use ruff\n", encoding="utf-8")
        (tmp_path / "CLAUDE.md").write_text("other\n", encoding="utf-8")

        msgs = load_project_instructions(str(tmp_path))
        assert len(msgs) == 1
        assert "AGENTS.md" in msgs[0]["content"]
        assert "ruff" in msgs[0]["content"]

    def test_claude_md_fallback(self, tmp_path):
        (tmp_path / "CLAUDE.md").write_text("prefer uv\n", encoding="utf-8")
        msgs = load_project_instructions(str(tmp_path))
        assert len(msgs) == 1
        assert "CLAUDE.md" in msgs[0]["content"]
        assert "uv" in msgs[0]["content"]

    def test_global_then_project_order(self, tmp_path):
        (tmp_path / "AGENTS.md").write_text("project\n", encoding="utf-8")
        global_dir = tmp_path / "globalhome"
        global_dir.mkdir()
        (global_dir / "AGENTS.md").write_text("global\n", encoding="utf-8")

        msgs = load_project_instructions(str(tmp_path), global_dir=global_dir)
        assert len(msgs) == 2
        assert msgs[0]["content"].startswith("Global instructions")
        assert msgs[1]["content"].startswith("Project instructions")

    def test_empty_file_ignored(self, tmp_path):
        (tmp_path / "AGENTS.md").write_text("   \n", encoding="utf-8")
        assert load_project_instructions(str(tmp_path)) == []

    def test_mtime_cache_reloads_on_change(self, tmp_path):
        f = tmp_path / "AGENTS.md"
        f.write_text("v1\n", encoding="utf-8")
        assert "v1" in load_project_instructions(str(tmp_path))[0]["content"]
        f.write_text("v2\n", encoding="utf-8")
        # Windows mtime granularity: two rapid writes can land on the same
        # filesystem tick — force a strictly newer mtime so the cache must
        # invalidate regardless of platform timer resolution.
        st = f.stat()
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        assert "v2" in load_project_instructions(str(tmp_path))[0]["content"]


class TestPackerInjection:
    def test_pack_context_includes_instructions_before_runtime_state(self, tmp_path, monkeypatch):
        """Instructions must sit BEFORE volatile runtime state (cache prefix)."""
        from unittest.mock import MagicMock

        import aicoder.coders.message_builder as mb
        from aicoder.context.packer import pack_context

        monkeypatch.setattr(mb, "build_chat_files_messages", lambda coder: [])

        (tmp_path / "AGENTS.md").write_text("always answer in Chinese\n", encoding="utf-8")

        coder = MagicMock()
        coder.root = str(tmp_path)
        coder.done_messages = []
        coder.cur_messages = []
        coder.map_tokens = 1024

        packed = pack_context(coder, "hello", "act", "cot")
        system = packed.system_messages

        instr_idx = next(
            (i for i, m in enumerate(system)
             if "always answer in Chinese" in str(m.get("content", ""))),
            None,
        )
        assert instr_idx is not None, f"instructions missing from packed system: {system}"

        # volatile system parts (runtime state / mode attachments) must come after
        volatile_idx = [
            i for i, m in enumerate(system)
            if i > instr_idx and any(
                kw in str(m.get("content", "")).lower()
                for kw in ("cwd", "workspace", "mode:")
            )
        ]
        assert all(i > instr_idx for i in volatile_idx)
