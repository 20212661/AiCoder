"""Workspace boundary — the single authority for tool path containment.

Chain of custody for every file tool:

    LLM → edit_file → WorkspaceGuard (this module) → PathPolicy → FileSystem

``resolve_workspace_path`` enforces containment (resolve-then-contain,
symlink-aware, case-insensitive on Windows). ``resolve_workspace_write_path``
additionally enforces the protected-path policy: agent writes to git
internals, agent state, secrets and credential files are denied by default
— `.git/hooks` especially is remote-code-execution-by-git-hook.

``read_file`` / ``write_file`` / ``edit_file`` (and future apply_patch /
create_file / delete_file tools) must all resolve through this module; no
handler may touch the filesystem with an unresolved path.
"""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path


class WorkspaceEscapeError(ValueError):
    """Raised when a path resolves outside the workspace root."""


class ProtectedPathError(ValueError):
    """Raised when a WRITE targets a protected path (git internals, secrets)."""


# Backwards-compatible alias (introduced as PathEscapeError in the P0 pass).
PathEscapeError = WorkspaceEscapeError


# ── Protected-path policy (writes denied by default) ──
# Patterns are matched against the workspace-relative posix path of the
# resolved target (fnmatch — case rules follow the OS).
PROTECTED_WRITE_PATTERNS: list[tuple[str, str]] = [
    (".git/*", "git internals (hooks/config/index) — code execution on next git operation"),
    ("*/.git/*", "git internals (hooks/config/index) — code execution on next git operation"),
    (".aicoder/*", "agent state directory (events/sessions) — breaks auditing"),
    ("*/.aicoder/*", "agent state directory (events/sessions) — breaks auditing"),
    (".env", "environment secrets"),
    ("*/.env", "environment secrets"),
    (".env.*", "environment secrets"),
    ("*/.env.*", "environment secrets"),
    (".ssh/*", "SSH keys and configuration"),
    ("*/.ssh/*", "SSH keys and configuration"),
    ("id_rsa*", "SSH private key"),
    ("*/id_rsa*", "SSH private key"),
    ("id_ed25519*", "SSH private key"),
    ("*/id_ed25519*", "SSH private key"),
    ("*.pem", "private key / certificate material"),
    ("*.key", "key material"),
    (".aws/credentials", "AWS credentials"),
    ("*/.aws/credentials", "AWS credentials"),
    (".netrc", "network credentials"),
    ("*/.netrc", "network credentials"),
    ("credentials", "credential file"),
    ("*/credentials", "credential file"),
]


def _protected_write_reason(rel_posix: str) -> str | None:
    for pattern, reason in PROTECTED_WRITE_PATTERNS:
        if fnmatch.fnmatch(rel_posix, pattern):
            return reason
    return None


def _containment_check(root_resolved: Path, resolved: Path, root: str, path: str) -> None:
    root_norm = os.path.normcase(str(root_resolved))
    res_norm = os.path.normcase(str(resolved))
    if res_norm != root_norm and not res_norm.startswith(root_norm + os.sep):
        raise WorkspaceEscapeError(
            f"Path traversal blocked: {path} resolves outside workspace {root}"
        )


def resolve_workspace_path(root: str, path: str) -> Path:
    """Resolve ``path`` under ``root`` and guarantee containment.

    Rules:
      - relative paths are joined onto the resolved root
      - absolute paths are allowed only when already inside the root
      - ``..`` segments and symlinks are resolved BEFORE the containment
        check (a path that only looks inside the root is not enough)
      - comparison is case-insensitive on Windows (normcase)

    Raises:
        WorkspaceEscapeError: the resolved path falls outside the root.
    """
    root_resolved = Path(root).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root_resolved / candidate
    resolved = candidate.resolve()
    _containment_check(root_resolved, resolved, root, path)
    return resolved


def is_inside_workspace(root: str, path: str, base: str | None = None) -> bool:
    """True when ``path`` resolves inside ``root``; never raises.

    A relative ``path`` is taken as relative to ``base`` — the directory the
    command using it will run in — when that is given, else to the root
    itself.  Containment is still against the root: a check that runs in a
    sub-project may only name files of the workspace, like any other.
    """
    try:
        root_resolved = Path(root).resolve()
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = Path(base or root).resolve() / candidate
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return False
    root_norm = os.path.normcase(str(root_resolved))
    res_norm = os.path.normcase(str(resolved))
    return res_norm == root_norm or res_norm.startswith(root_norm + os.sep)


def resolve_workspace_write_path(root: str, path: str) -> Path:
    """Resolve a WRITE target: containment + protected-path policy.

    Everything ``resolve_workspace_path`` enforces, plus: the agent may not
    write git internals (``.git/hooks`` is code execution), the agent state
    directory, environment secrets, or credential/key files by default.

    Raises:
        WorkspaceEscapeError: the resolved path falls outside the root.
        ProtectedPathError: the target is protected against agent writes.
    """
    resolved = resolve_workspace_path(root, path)
    root_resolved = Path(root).resolve()
    try:
        rel = resolved.relative_to(root_resolved)
    except ValueError:
        # Absolute-inside-root edge: normcase-insensitive containment held,
        # relative_to may still fail on drive-letter case — fall back to
        # os.path.relpath which handles it.
        rel = Path(os.path.relpath(str(resolved), str(root_resolved)))
    reason = _protected_write_reason(rel.as_posix())
    if reason:
        raise ProtectedPathError(
            f"Protected path blocked: {path} — {reason}. "
            "Agent writes are not allowed here by default."
        )
    return resolved


class WorkspaceGuard:
    """Per-root facade over the module functions, for handlers and future
    tools (apply_patch / create_file / delete_file) to reuse verbatim."""

    def __init__(self, root: str):
        self.root = root

    def resolve_read(self, path: str) -> Path:
        return resolve_workspace_path(self.root, path)

    def resolve_write(self, path: str) -> Path:
        return resolve_workspace_write_path(self.root, path)
