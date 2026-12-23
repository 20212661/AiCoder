"""Compat shim — the workspace boundary lives in aicoder.security.workspace.

Kept so existing imports (handlers, tests, shell_policy's lazy import)
continue to work; new code should import from aicoder.security.workspace.
"""
from ..security.workspace import (
    PathEscapeError,
    ProtectedPathError,
    WorkspaceEscapeError,
    WorkspaceGuard,
    is_inside_workspace,
    resolve_workspace_path,
    resolve_workspace_write_path,
)

__all__ = [
    "PathEscapeError",
    "ProtectedPathError",
    "WorkspaceEscapeError",
    "WorkspaceGuard",
    "is_inside_workspace",
    "resolve_workspace_path",
    "resolve_workspace_write_path",
]
