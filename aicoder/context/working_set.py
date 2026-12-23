"""WorkingSet — activity-based file ranking for context selection.

Tracks which files the agent recently read / wrote / searched / broke and
ranks them by event weight × recency decay. The ranking feeds
``context.repo_ranker`` so the repo-map layer of the packed context prefers
files the current task actually touches — closer to a mature coding agent
than a static repo map.

Event kinds and base weights (deterministic, no ML):
    explicit  100  user explicitly referenced the file
    write      50  edit_file / write_file modified it
    error      40  file involved in a failed verification round
    read       30  read_file read it
    dep        20  symbol / dependency relationship (reserved for the
                    symbol index to report importers of touched modules)
    search     10  appeared in search results / tool traces

Recency: a score decays with a half-life of 15 minutes, so a file read an
hour ago contributes 1/16 of a fresh event of the same kind.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

KIND_WEIGHTS: dict[str, float] = {
    "explicit": 100.0,
    "write": 50.0,
    "error": 40.0,
    "read": 30.0,
    "dep": 20.0,
    "search": 10.0,
}

HALF_LIFE_SECONDS = 15 * 60
MAX_TRACKED_FILES = 500


@dataclass
class WorkingSetEntry:
    """One ranked file: normalized path, decayed score, contributing kinds."""

    path: str
    score: float
    reasons: list[str]


def _normalize(path: str, root: str) -> str | None:
    """Normalize a path to a root-relative, forward-slash form.

    Returns None for paths that cannot be relativized (different drive on
    Windows) — such events are kept with their normalized absolute form.
    """
    p = path.replace("\\", "/")
    if not root:
        return p
    try:
        rel = os.path.relpath(p, root.replace("\\", "/"))
    except (ValueError, TypeError):
        return p
    if rel.startswith(".."):
        return p
    return rel.replace("\\", "/")


class WorkingSet:
    """Per-session working set of files touched by recent activity."""

    def __init__(self, root: str = "", clock=time.time):
        self._root = root
        self._clock = clock
        # rel path -> {event kind -> latest timestamp}
        self._events: dict[str, dict[str, float]] = {}

    # -- recording ----------------------------------------------------------

    def record(self, path: str, kind: str, ts: float | None = None) -> None:
        """Record one activity event for *path*.

        Only the latest timestamp per (path, kind) is kept; callers may
        replay events in any order.
        """
        if kind not in KIND_WEIGHTS or not path:
            return
        rel = _normalize(path, self._root)
        if rel is None:
            return
        now = self._clock() if ts is None else ts
        kinds = self._events.setdefault(rel, {})
        if now >= kinds.get(kind, -1.0):
            kinds[kind] = now
        if len(self._events) > MAX_TRACKED_FILES:
            self._prune()

    def record_many(self, paths, kind: str, ts: float | None = None) -> None:
        for p in paths:
            self.record(p, kind, ts=ts)

    # -- querying -----------------------------------------------------------

    def score(self, path: str, now: float | None = None) -> float:
        """Decayed score for *path* (0.0 when never recorded)."""
        rel = _normalize(path, self._root)
        if rel is None or rel not in self._events:
            return 0.0
        return self._score_kinds(self._events[rel], now)

    def top(self, n: int = 10, exclude=()) -> list[WorkingSetEntry]:
        """Highest-scoring files, sorted by score desc then path asc."""
        now = self._clock()
        entries = [
            WorkingSetEntry(
                path=rel,
                score=round(self._score_kinds(kinds, now), 4),
                reasons=sorted(kinds, key=lambda k: -KIND_WEIGHTS[k]),
            )
            for rel, kinds in self._events.items()
            if rel not in exclude
        ]
        entries.sort(key=lambda e: (-e.score, e.path))
        return entries[:n]

    def known_paths(self) -> set[str]:
        return set(self._events)

    # -- internals ----------------------------------------------------------

    def _score_kinds(self, kinds: dict[str, float], now: float | None) -> float:
        now = self._clock() if now is None else now
        best = 0.0
        for kind, ts in kinds.items():
            weight = KIND_WEIGHTS.get(kind, 0.0)
            if weight <= 0:
                continue
            age = max(0.0, now - ts)
            decay = 0.5 ** (age / HALF_LIFE_SECONDS)
            best = max(best, weight * decay)
        return best

    def _prune(self) -> None:
        """Keep only the MAX_TRACKED_FILES highest-scoring entries."""
        now = self._clock()
        scored = sorted(
            self._events.items(),
            key=lambda kv: (-self._score_kinds(kv[1], now), kv[0]),
        )
        self._events = dict(scored[:MAX_TRACKED_FILES])


def record_dependency_event(working_set, coder, edited_path: str) -> None:
    """After editing a module, bump its importers in the working set.

    The importers are exactly the files whose behavior a change to
    *edited_path* may affect — pulling them into context keeps the model
    oriented on the blast radius (uses the 'dep' weight, 20).
    """
    if working_set is None:
        return
    try:
        rel = _normalize(edited_path, getattr(coder, "root", "") or "")
        module = str(rel or edited_path).replace("/", ".").removesuffix(".__init__").removesuffix(".py")
        if not module:
            return
        index = getattr(coder, "_symbol_index", None)
        if index is None:
            from .symbol_index import SymbolIndex
            index = SymbolIndex(root=getattr(coder, "root", "") or ".")
            coder._symbol_index = index
        for importer in index.find_importers(module):
            working_set.record(importer, "dep")
    except Exception:
        pass  # context enrichment must never break the tool loop


def record_tool_event(
    working_set: "WorkingSet | None",
    tool_name: str,
    params: dict,
    result_files: list[str],
) -> None:
    """Translate one executed tool call into working-set events.

    Map (deterministic, read-only tools record weaker events):
      read_file               -> read    on params["path"]
      edit_file / write_file  -> write   on params["path"]
      search_files            -> search  on params["path"] (scope)
      any tool                -> search  on every file listed in the result
    """
    if working_set is None:
        return
    kind = {"read_file": "read", "edit_file": "write", "write_file": "write"}.get(tool_name)
    path = params.get("path", "") if isinstance(params, dict) else ""
    if kind and path:
        working_set.record(path, kind)
    elif tool_name == "search_files" and path:
        working_set.record(path, "search")
    for f in result_files:
        if f:
            working_set.record(f, "search")


def key_paths(working_set: "WorkingSet | None", n: int = 10) -> list[str]:
    """The files the current task is about, best first (possibly empty)."""
    if working_set is None:
        return []
    try:
        return [entry.path for entry in working_set.top(n)]
    except Exception:
        return []


def relevance_of(working_set: "WorkingSet | None", path: str) -> float:
    """0..1 — how much a tool result about *path* matters to the current
    task, from the working set (W4 / H11: outputs about key files are the
    last to be shortened)."""
    if working_set is None or not path:
        return 0.0
    try:
        score = working_set.score(path)
    except Exception:
        return 0.0
    return max(0.0, min(1.0, score / KIND_WEIGHTS["explicit"]))


def call_relevance(working_set: "WorkingSet | None"):
    """``relevance(result, call)`` for :func:`aicoder.context.packer.compact_messages`:
    the working-set score of the path the round's tool calls name."""
    import json

    def relevance(_result, call) -> float:
        if working_set is None:
            return 0.0
        best = 0.0
        for tool_call in (call.get("tool_calls") or []) if isinstance(call, dict) else []:
            arguments = (tool_call.get("function") or {}).get("arguments") or ""
            try:
                params = json.loads(arguments) if isinstance(arguments, str) else dict(arguments or {})
            except (TypeError, ValueError):
                params = {}
            path = str(params.get("path") or params.get("file") or "")
            best = max(best, relevance_of(working_set, path))
        return best

    return relevance
