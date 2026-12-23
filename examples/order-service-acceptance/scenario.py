"""The W3 order-service scenario as data: the sample, the reference solution
and what the scripted model writes in each round.

Used by ``aicoder/tests/test_project_verification.py``,
``aicoder/tests/test_repair_loop.py`` and the evidence generator under
``docs/stages/evidence/W3/``.  It does not import aicoder.
"""
from __future__ import annotations

import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLE = HERE.parent / "order-service"       # the pristine initial state
REFERENCE = HERE / "reference"               # the reference solution
SCRIPTED = HERE / "scripted"                 # what the scripted model writes

MAIN = "src/main/java/com/example/orders"
TEST = "src/test/java/com/example/orders"

#: The user's request, exactly as the benchmark states it.
GOAL = "按状态分页查询订单，保留旧接口兼容性（需求见 README.md）。"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def reference_files() -> dict[str, str]:
    """The reference solution — every file it adds or changes."""
    return {
        f"{MAIN}/OrderPage.java": _read(REFERENCE / "OrderPage.java"),
        f"{MAIN}/OrderService.java": _read(REFERENCE / "OrderService.java"),
        f"{MAIN}/OrderController.java": _read(REFERENCE / "OrderController.java"),
        f"{TEST}/OrderServicePagingTest.java": _read(REFERENCE / "OrderServicePagingTest.java"),
    }


def round1_files() -> dict[str, str]:
    """First patch: the feature together with its tests — and a page-boundary
    bug.  ``subList`` is not clamped to the end of the matched list, so the
    last (partial) page and every page beyond it throw."""
    files = reference_files()
    files[f"{MAIN}/OrderService.java"] = _read(SCRIPTED / "OrderService.round1.java")
    return files


def round2_files() -> dict[str, str]:
    """The repair: only the service changes."""
    return {f"{MAIN}/OrderService.java": _read(REFERENCE / "OrderService.java")}


def unrelated_failure_files() -> dict[str, str]:
    """A failing test that has nothing to do with the task (W3-5)."""
    return {f"{TEST}/LegacyExportTest.java": _read(SCRIPTED / "LegacyExportTest.java")}


def write_files(sample: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = Path(sample, *rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")


def fresh_sample(target: Path) -> Path:
    """Copy the pristine sample — sources, wrapper, pom; no build output."""
    shutil.copytree(
        SAMPLE, target, dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("target", "*.log", ".git"),
    )
    return target


def apply_reference(sample: Path) -> None:
    write_files(sample, reference_files())
