"""Project instruction files — AGENTS.md / CLAUDE.md loading.

Mainstream agents read project instructions first; AiCoder previously only
listed these files in the repo ranker without ever loading them. Loaded
content is injected into the packed system section AFTER the base system
prompt and BEFORE per-turn runtime state — instructions belong to the
stable prefix (prompt-cache friendly), runtime state does not.

Resolution order (first found wins per level, global + project merge):
    global:  ~/.aicoder/AGENTS.md
    project: <root>/AGENTS.md, then <root>/CLAUDE.md
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
_GLOBAL_DIR = Path.home() / ".aicoder"

# path -> (mtime, text); avoids re-reading unchanged files every turn
_cache: dict[str, tuple[float, str]] = {}

MAX_INSTRUCTION_BYTES = 64 * 1024


def _read_cached(path: Path) -> str:
    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        _cache.pop(key, None)
        return ""
    cached = _cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:MAX_INSTRUCTION_BYTES]
    except OSError:
        return ""
    _cache[key] = (mtime, text)
    return text


def find_instruction_file(root: str) -> str | None:
    """First existing project instruction file under *root*."""
    for name in PROJECT_INSTRUCTION_FILES:
        candidate = Path(root) / name
        if candidate.is_file():
            return name
    return None


def load_project_instructions(root: str, global_dir: Path | None = None) -> list[dict]:
    """Instruction messages for the packed system section.

    Returns one system message per source found (global then project), or
    an empty list. Content is truncated defensively; files never crash the
    context assembly.
    """
    messages: list[dict] = []

    global_path = (global_dir or _GLOBAL_DIR) / "AGENTS.md"
    global_text = _read_cached(global_path)
    if global_text.strip():
        messages.append({
            "role": "system",
            "content": f"Global instructions (~/.aicoder/AGENTS.md):\n{global_text.strip()}",
        })

    name = find_instruction_file(root) if root else None
    if name:
        text = _read_cached(Path(root) / name)
        if text.strip():
            messages.append({
                "role": "system",
                "content": f"Project instructions ({name}):\n{text.strip()}",
            })

    return messages


def build_project_instruction_messages(root: str) -> list[dict]:
    """Alias used by the context packer (keeps import sites explicit)."""
    return load_project_instructions(root)


def reset_cache() -> None:
    """Test hook — clear the mtime cache."""
    _cache.clear()


def instruction_sources(root: str) -> list[str]:
    """Human-readable list of active instruction sources (for status/trace)."""
    sources: list[str] = []
    if _read_cached(_GLOBAL_DIR / "AGENTS.md").strip():
        sources.append(os.path.join("~", ".aicoder", "AGENTS.md"))
    name = find_instruction_file(root) if root else None
    if name:
        sources.append(name)
    return sources
