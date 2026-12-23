"""Security primitives — workspace boundary, shell policy, permission service.

Modules:
  workspace   the WorkspaceGuard: path containment + protected-path policy
"""
from .workspace import (
    PathEscapeError,
    ProtectedPathError,
    WorkspaceEscapeError,
    WorkspaceGuard,
    resolve_workspace_path,
    resolve_workspace_write_path,
)

__all__ = [
    "PathEscapeError",
    "ProtectedPathError",
    "WorkspaceEscapeError",
    "WorkspaceGuard",
    "resolve_workspace_path",
    "resolve_workspace_write_path",
]
