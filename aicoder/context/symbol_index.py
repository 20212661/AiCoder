"""SymbolIndex — tree-sitter symbol extraction and navigation.

Provides ``find_symbol`` / ``find_references`` / ``find_importers`` over the
workspace without a language server.  It reuses the tree-sitter query files
shipped for the repo map, but — unlike creating a ``RepoMap`` per file —
compiles each language's query once and caches parsed tags per file (mtime),
so repeated lookups are cheap and incremental.

Built lazily on first use; never built at agent startup.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from grep_ast import filename_to_lang

try:
    # tree-sitter-languages bundles parsers in its wheel (offline-safe).
    # Preferred over grep_ast.tsl, which prefers tree-sitter-language-pack —
    # newer pack versions download parser binaries from GitHub at runtime,
    # which fails (with a long network timeout) on restricted networks.
    from tree_sitter_languages import get_language, get_parser
except ImportError:  # pragma: no cover - fallback when only the pack exists
    from grep_ast.tsl import get_language, get_parser

from ..repomap import get_scm_fname

SUPPORTED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx",
    ".rs", ".go", ".java", ".c", ".h", ".cpp", ".hpp",
    ".rb", ".swift", ".kt", ".cs", ".php",
}

_SKIP_DIRS = {
    "node_modules", "__pycache__", ".git", ".venv", "venv", "env",
    "dist", "build", ".mypy_cache", ".pytest_cache", ".tox",
    "target", ".next", ".nuxt", "vendor", ".mimosa",
}

MAX_HITS = 50


@dataclass
class SymbolHit:
    """One symbol occurrence: a definition or a reference."""

    name: str
    kind: str  # "def" | "ref"
    file: str  # root-relative path, forward slashes
    line: int  # 1-based

    def format(self) -> str:
        return f"{self.file}:{self.line}  [{self.kind}] {self.name}"


class SymbolIndex:
    """Lazily-built, incrementally-cached symbol index over a source root."""

    # Class-level shared caches: compiling a tree-sitter query (or loading
    # the language pack) is expensive — share compiled queries across all
    # SymbolIndex instances in the process so per-instance lookups are cheap.
    _shared_queries: dict[str, object] = {}
    _shared_scm_cache: dict[str, str] = {}

    def __init__(self, root: str, max_files: int = 300):
        self._root = str(Path(root).resolve()) if root else str(Path.cwd())
        self._max_files = max_files
        # rel path -> (mtime, [(line0, name, kind), ...])
        self._file_cache: dict[str, tuple[float, list[tuple[int, str, str]]]] = {}
        # rel path -> tags, rebuilt on every refresh() walk
        self._file_tags: dict[str, list[tuple[int, str, str]]] = {}

    # -- public API ---------------------------------------------------------

    def find_symbol(self, name: str, substring: bool = False) -> list[SymbolHit]:
        """Locate definitions matching *name* (exact by default)."""
        self._refresh()
        return self._collect("def", name, substring)

    def find_definition(self, name: str, from_file: str = "") -> list[SymbolHit]:
        """Resolve where *name* is defined, walking imports when given a source file.

        Resolution order:
          1. definitions inside *from_file* itself
          2. ``from <module> import <name>`` / ``import <module>`` in
             *from_file*, resolved to a repo file (pkg.mod → pkg/mod.py or
             pkg/mod/__init__.py), then definitions inside that file
          3. whole-repo find_symbol fallback
        """
        self._refresh()
        if from_file:
            local = [h for h in self._collect("def", name, False) if h.file == from_file.replace("\\", "/")]
            if local:
                return local
            module = self._imported_module_for(from_file, name)
            if module:
                target = self.module_to_file(module)
                if target:
                    hits = [h for h in self._collect("def", name, False) if h.file == target]
                    if hits:
                        return hits
        return self._collect("def", name, False)

    def _imported_module_for(self, from_file: str, name: str) -> str | None:
        """Module from which *name* is imported in *from_file* (text scan)."""
        text = self._read_text(os.path.join(self._root, from_file.replace("\\", "/")))
        if not text:
            return None
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("from "):
                # from pkg.mod import a, b
                m = re.match(r"from\s+([\w.]+)\s+import\s+(.+)$", stripped)
                if m:
                    imported = [p.strip().split(" as ")[0].strip() for p in m.group(2).split(",")]
                    if name in imported or f"{m.group(1).split('.')[-1]}" == name:
                        return m.group(1)
            elif stripped.startswith("import "):
                m = re.match(r"import\s+([\w.]+)(?:\s+as\s+\w+)?$", stripped)
                if m and m.group(1).split(".")[-1] == name:
                    return m.group(1)
        return None

    def module_to_file(self, module: str) -> str | None:
        """Repo-relative file path for a dotted module name, or None."""
        rel = module.replace(".", "/")
        for candidate in (rel + ".py", rel + "/__init__.py"):
            if candidate.replace("\\", "/") in self._file_tags:
                return candidate
        return None

    def find_references(self, name: str, substring: bool = False) -> list[SymbolHit]:
        """Locate reference sites (usages) matching *name*, excluding definitions."""
        self._refresh()
        return self._collect("ref", name, substring)

    def find_importers(self, module: str) -> list[str]:
        """Files whose text contains an import of the dotted *module* path."""
        self._refresh()
        hits: list[str] = []
        needle = module.strip()
        if not needle:
            return hits
        for rel in sorted(self._file_tags):
            abs_path = os.path.join(self._root, rel)
            text = self._read_text(abs_path)
            if not text:
                continue
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith(("import ", "from ")) and needle in stripped:
                    hits.append(rel)
                    break
        return hits

    def stats(self) -> dict:
        self._refresh()
        return {"files_indexed": len(self._file_tags), "root": self._root}

    # -- internals ----------------------------------------------------------

    def _collect(self, kind: str, name: str, substring: bool) -> list[SymbolHit]:
        needle = name.strip()
        if not needle:
            return []
        hits: list[SymbolHit] = []
        for rel, tags in self._file_tags.items():
            for line0, tag_name, tag_kind in tags:
                if tag_kind != kind:
                    continue
                if tag_name == needle or (substring and needle.lower() in tag_name.lower()):
                    hits.append(SymbolHit(name=tag_name, kind=tag_kind, file=rel, line=line0 + 1))
                    if len(hits) >= MAX_HITS:
                        return hits
        hits.sort(key=lambda h: (h.file, h.line))
        return hits

    def _refresh(self) -> None:
        """Walk the workspace and (re)extract tags for supported files.

        Runs on every query: the os.walk is cheap, and per-file extraction is
        mtime-cached in ``_file_cache`` so only new/changed files re-parse.
        Files deleted since the last walk drop out of ``_file_tags``.
        """
        tags_by_file: dict[str, list[tuple[int, str, str]]] = {}
        count = 0
        for dirpath, dirnames, filenames in os.walk(self._root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
            for fn in filenames:
                if os.path.splitext(fn)[1].lower() not in SUPPORTED_EXTENSIONS:
                    continue
                abs_path = os.path.join(dirpath, fn)
                rel = os.path.relpath(abs_path, self._root).replace("\\", "/")
                tags_by_file[rel] = self._extract_tags(abs_path, rel)
                count += 1
                if count >= self._max_files:
                    self._file_tags = tags_by_file
                    return
        self._file_tags = tags_by_file

    def _extract_tags(self, abs_path: str, rel: str) -> list[tuple[int, str, str]]:
        try:
            mtime = os.path.getmtime(abs_path)
        except OSError:
            return []
        cached = self._file_cache.get(rel)
        if cached and cached[0] == mtime:
            return cached[1]

        tags: list[tuple[int, str, str]] = self._parse_tags(abs_path)
        self._file_cache[rel] = (mtime, tags)
        return tags

    def _parse_tags(self, abs_path: str) -> list[tuple[int, str, str]]:
        lang = filename_to_lang(abs_path)
        if not lang:
            return []
        try:
            language = get_language(lang)
            if not language:
                return []
            query = self._get_query(lang, language)
            if query is None:
                return []
            parser = get_parser(lang)
        except Exception:
            return []

        code = self._read_text(abs_path)
        if not code:
            return []
        if not code.endswith("\n"):
            code += "\n"

        tags: list[tuple[int, str, str]] = []
        try:
            tree = parser.parse(bytes(code, "utf-8"))
            for node, capture_name in self._run_captures(query, tree.root_node):
                kind = "def" if "definition" in capture_name else "ref"
                tags.append((node.start_point[0], node.text.decode("utf-8", "replace"), kind))
        except Exception:
            return []
        return tags

    def _get_query(self, lang: str, language):
        queries = SymbolIndex._shared_queries
        scm_cache = SymbolIndex._shared_scm_cache
        if lang in queries:
            return queries[lang]
        query_text = scm_cache.get(lang)
        if query_text is None:
            scm_fname = get_scm_fname(lang)
            if not scm_fname or not Path(scm_fname).exists():
                queries[lang] = None
                return None
            query_text = Path(scm_fname).read_text(encoding="utf-8", errors="replace")
            scm_cache[lang] = query_text
        try:
            query = language.query(query_text)
        except Exception:
            query = None
        queries[lang] = query
        return query

    @staticmethod
    def _run_captures(query, node):
        """Yield (node, capture_name) across tree-sitter 0.23 / 0.24 APIs."""
        try:
            captures = query.captures(node)
            if isinstance(captures, dict):
                for capture_name, nodes in captures.items():
                    for n in nodes:
                        yield n, capture_name
            else:
                for n, capture_name in captures:
                    yield n, capture_name
        except Exception:
            return

    @staticmethod
    def _read_text(abs_path: str) -> str:
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""
