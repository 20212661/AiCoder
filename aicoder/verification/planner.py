"""Verification planner — derive verification tasks from changed files.

Instead of hardcoded commands, the planner maps each changed file to
project-appropriate checks, detecting the project's configured tooling:

- lint:      ``ruff`` when ``[tool.ruff]`` is configured in pyproject.toml,
             else ``flake8`` (matching the built-in default)
- typecheck: ``mypy`` only when the project configures it
             (``[tool.mypy]`` or ``mypy.ini``); TypeScript files get
             ``tsc --noEmit`` when a tsconfig.json exists
- tests:     a pytest task is planned ONLY when matching test files resolve
             for the changed sources — never falls through to the full suite
             via an empty argument list

Level semantics match ``verification.policy``:
light = syntax, standard = +lint +typecheck, strict = unchanged gating.
Planned ``test_subset`` tasks run at *standard* level (relevant tests belong
in the normal act-mode loop), which is a deliberate upgrade over the old
strict-only gating.
"""
from __future__ import annotations

import os
from pathlib import Path

from .policy import VerificationPolicy, _VERIFICATION_LEVEL_ORDER
from .types import VerificationTask


def plan_verification_tasks(
    changed_files: list[str],
    root: str = ".",
    mode: str = "act",
    policy: VerificationPolicy | None = None,
) -> list[VerificationTask]:
    """Plan verification tasks for *changed_files* under project at *root*."""
    policy = policy or VerificationPolicy()
    level = policy.effective_level(mode)
    level_rank = _VERIFICATION_LEVEL_ORDER[level]

    # Extension trigger gate (same semantics as select_verification_tasks)
    if changed_files is not None and policy.file_trigger_patterns:
        has_trigger = any(
            any(f.endswith(ext) for ext in policy.file_trigger_patterns)
            for f in changed_files
        )
        if not has_trigger:
            return []

    py_files = [f for f in (changed_files or []) if f.endswith(".py")]
    ts_files = [f for f in (changed_files or []) if f.endswith((".ts", ".tsx", ".js", ".jsx"))]

    tasks: list[VerificationTask] = []
    if py_files:
        tasks.append(VerificationTask(
            task_id="syntax_check",
            name="Python Syntax Check",
            command="python -m py_compile {files}",
            required=True,
            timeout_ms=30_000,
            level="light",
        ))
        tasks.append(_lint_task(py_files, root))
        if _project_configures_mypy(root):
            tasks.append(VerificationTask(
                task_id="type_check",
                name="Type Check (mypy)",
                command="python -m mypy {files} --no-error-summary",
                required=False,
                timeout_ms=90_000,
                level="standard",
            ))
        test_files = _resolve_test_files(root, py_files)
        if test_files:
            tasks.append(VerificationTask(
                task_id="test_subset",
                name="Related Tests",
                command=f"python -m pytest {' '.join(test_files)} -x -q",
                required=False,
                timeout_ms=120_000,
                level="standard",
            ))

    if ts_files and (Path(root) / "tsconfig.json").exists():
        tasks.append(VerificationTask(
            task_id="type_check",
            name="TypeScript Type Check",
            command="npx tsc --noEmit",
            required=False,
            timeout_ms=120_000,
            level="standard",
        ))

    # Apply allow/block lists + level gate
    selected = []
    for task in tasks:
        if _VERIFICATION_LEVEL_ORDER.get(task.level, 1) > level_rank:
            continue
        if task.task_id in policy.blocked_tasks:
            continue
        if policy.allowed_tasks and task.task_id not in policy.allowed_tasks:
            continue
        selected.append(task)
    return selected


def _lint_task(py_files: list[str], root: str) -> VerificationTask:
    if _project_configures_ruff(root):
        return VerificationTask(
            task_id="lint",
            name="Lint (ruff)",
            command="python -m ruff check {files}",
            required=False,
            timeout_ms=60_000,
            level="standard",
        )
    return VerificationTask(
        task_id="lint",
        name="Lint",
        command="python -m flake8 {files} --max-line-length=120",
        required=False,
        timeout_ms=60_000,
        level="standard",
    )


def _project_configures_ruff(root: str) -> bool:
    return _pyproject_has_section(root, "tool.ruff")


def _project_configures_mypy(root: str) -> bool:
    return (
        _pyproject_has_section(root, "tool.mypy")
        or (Path(root) / "mypy.ini").exists()
    )


def _pyproject_has_section(root: str, section: str) -> bool:
    """Textual section check — avoids tomllib (3.11+) to stay 3.10-compatible."""
    pyproject = Path(root) / "pyproject.toml"
    try:
        text = pyproject.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return f"[{section}]" in text


def _resolve_test_files(root: str, py_files: list[str]) -> list[str]:
    """Test files related to the changed sources (by naming convention).

    A changed file that is itself a test counts; otherwise look for the
    sibling test_{stem}.py / {stem}_test.py conventions next to the file or
    in an adjacent tests/ directory.
    """
    test_files: list[str] = []
    root_path = Path(root)
    for f in py_files:
        p = Path(f)
        if p.name.startswith("test_") or p.name.endswith("_test.py"):
            test_files.append(f)
            continue
        stem = p.stem
        parent = p.parent
        for c in (
            parent / f"test_{stem}.py",
            parent / f"{stem}_test.py",
            parent / "tests" / f"test_{stem}.py",
            parent / "test" / f"test_{stem}.py",
        ):
            if (root_path / c).exists():
                test_files.append(str(c))
                break
    return test_files


def format_failure_feedback(round_dict: dict) -> str:
    """Render a failed verification round as compact model-facing diagnostics."""
    lines: list[str] = []
    for r in round_dict.get("results", []):
        status = r.get("status", "")
        if status in ("passed", "skipped"):
            continue
        task_id = r.get("task_id", "check")
        detail = r.get("output_preview") or r.get("error_message") or "no output"
        detail = detail.strip()
        if len(detail) > 400:
            detail = detail[:400] + "..."
        label = "FAILED" if status == "failed" else status.upper()
        lines.append(f"- {task_id} {label}: {detail}")
    if not lines:
        return ""
    return "Verification failed after your edits. Fix these and re-run:\n" + "\n".join(lines)
