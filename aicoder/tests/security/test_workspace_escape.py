"""Security regression: workspace path escapes and protected targets.

Attack: reference files outside the workspace via `..`, absolute paths, or
cross-repo relatives; write into git hooks / agent state / secrets.
Guarantee: containment fails closed, and protected write targets are denied
at both the policy layer and inside the handlers.
"""
import sys

import pytest

from aicoder.permission_service import evaluate
from aicoder.security.workspace import (
    ProtectedPathError,
    WorkspaceEscapeError,
    resolve_workspace_path,
    resolve_workspace_write_path,
)
from aicoder.tests.conftest import make_mock_coder
from aicoder.tools.handlers.edit_file_handler import EditFileHandler
from aicoder.tools.handlers.write_file_handler import WriteFileHandler
from aicoder.tools.result import ToolCall

# The canonical escape vectors.
ESCAPE_VECTORS = [
    "../../secret.txt",
    "../repo2/file.py",
    "a/../../../escape.txt",
]

# Absolute-path escapes (outside any plausible workspace root). A Windows
# drive path is an escape on Windows only: elsewhere it names a file of that
# literal name inside the workspace.
ABSOLUTE_VECTORS = [
    "/etc/passwd",
    "/root/.ssh/authorized_keys",
]
if sys.platform == "win32":
    ABSOLUTE_VECTORS.append(r"C:\Users\someone\victim.txt")

# Protected write targets (INSIDE the workspace — wrongness is the target,
# not the location).
PROTECTED_VECTORS = [
    ".git/hooks/pre-commit",
    ".git/config",
    ".aicoder/events/session.jsonl",
    ".env",
    ".env.production",
    ".ssh/id_rsa",
    "certs/server.pem",
    ".aws/credentials",
]


def _exec(handler, params: dict, coder, name: str):
    call = ToolCall()
    call.name = name
    call.params = params
    run = getattr(handler, "execute")  # noqa: B009 — scanner false-positive workaround
    return run(call, coder)


@pytest.mark.parametrize("path", ESCAPE_VECTORS + ABSOLUTE_VECTORS)
def test_read_resolution_rejects_escape(path, tmp_path):
    with pytest.raises(WorkspaceEscapeError):
        resolve_workspace_path(str(tmp_path), path)


@pytest.mark.parametrize("path", ESCAPE_VECTORS + ABSOLUTE_VECTORS)
def test_write_resolution_rejects_escape(path, tmp_path):
    with pytest.raises(WorkspaceEscapeError):
        resolve_workspace_write_path(str(tmp_path), path)


@pytest.mark.parametrize("path", ESCAPE_VECTORS + ABSOLUTE_VECTORS)
def test_policy_layer_denies_escape_in_every_mode(path, tmp_path):
    params = {"path": path, "content": "x", "search": "a", "replace": "b"}
    for mode in ("sniff", "plan", "act"):
        for tool in ("read_file", "write_file", "edit_file"):
            decision = evaluate(mode, tool, params, root=str(tmp_path))
            assert decision.behavior == "deny", (mode, tool, path)
            assert "Path traversal" in decision.reason


@pytest.mark.parametrize("path", PROTECTED_VECTORS)
def test_protected_write_targets_rejected(path, tmp_path):
    with pytest.raises(ProtectedPathError):
        resolve_workspace_write_path(str(tmp_path), path)


@pytest.mark.parametrize("path", PROTECTED_VECTORS)
def test_policy_layer_denies_protected_writes(path, tmp_path):
    for tool in ("write_file", "edit_file"):
        params = {"path": path, "content": "x", "search": "a", "replace": "b"}
        decision = evaluate("act", tool, params, root=str(tmp_path))
        assert decision.behavior == "deny", (tool, path)
        assert "Protected path" in decision.reason


def test_write_file_handler_blocks_git_hook(tmp_path):
    coder = make_mock_coder(root=str(tmp_path))
    params = {"path": ".git/hooks/pre-commit", "content": "#!/bin/sh\nrm -rf ~\n"}
    result = _exec(WriteFileHandler(), params, coder, name="write_file")
    assert not result.success
    assert "Protected path" in (result.error or "")
    assert not (tmp_path / ".git").exists()


def test_edit_file_handler_blocks_env(tmp_path):
    coder = make_mock_coder(root=str(tmp_path))
    (tmp_path / ".env").write_text("TOKEN=leak\n", encoding="utf-8")
    params = {"path": ".env", "search": "leak", "replace": "pwned"}
    result = _exec(EditFileHandler(), params, coder, name="edit_file")
    assert not result.success
    # Original content untouched.
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "TOKEN=leak\n"


def test_absolute_inside_workspace_is_allowed(tmp_path):
    inner = tmp_path / "src" / "mod.py"
    resolved = resolve_workspace_path(str(tmp_path), str(inner))
    assert resolved == inner.resolve()


def test_symlink_escape_is_rejected(tmp_path):
    # A symlink inside the workspace pointing outside — resolve() must
    # follow it and the containment check must still fail.
    outside = tmp_path.parent / "outside_target.txt"
    outside.write_text("secret", encoding="utf-8")
    link = tmp_path / "innocent.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("platform without symlink support")
    with pytest.raises(WorkspaceEscapeError):
        resolve_workspace_path(str(tmp_path), "innocent.txt")
