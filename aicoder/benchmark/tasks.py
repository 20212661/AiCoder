"""Benchmark tasks — fixed coding tasks with deterministic validators.

Each task stages a tiny fixture repository, gives the agent a natural-language
prompt, and validates the outcome with a script — never by inspecting the
agent's transcript. Validators run ``python`` inside the fixture directory, so
they exercise the real artifact, and they must pass on the solved fixture and
fail on the broken one (covered by the harness tests).
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


@dataclass
class BenchmarkTask:
    id: str
    description: str
    prompt: str
    mode: str = "act"
    tags: list[str] = field(default_factory=list)
    setup: Callable[[Path], None] = None
    validate: Callable[[Path], tuple[bool, str]] = None


def _run_py(tmp: Path, code: str) -> tuple[bool, str]:
    """Run a python one-liner inside *tmp*; pass on exit 0."""
    proc = subprocess.run(
        ["python", "-c", code],
        cwd=str(tmp),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode == 0:
        return True, "ok"
    out = (proc.stdout + proc.stderr).strip()[:300]
    return False, out or f"exit {proc.returncode}"


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

def _setup_fix_import(tmp: Path) -> None:
    (tmp / "helpers.py").write_text(
        "def compute_total(items):\n    return sum(items)\n", encoding="utf-8"
    )
    (tmp / "utils.py").write_text(
        "from helpers import calculate_total\n\n"
        "def report(items):\n    return calculate_total(items)\n",
        encoding="utf-8",
    )


TASK_FIX_IMPORT = BenchmarkTask(
    id="fix_import_error",
    description="修复 utils.py 中的错误导入，使 report() 可用",
    prompt="utils.py 里有一个错误的 import，导致 report() 不能用。请修复它，不要改动 helpers.py 的函数名。",
    tags=["bugfix", "import"],
    setup=_setup_fix_import,
    validate=lambda tmp: _run_py(tmp, "import utils; assert utils.report([1, 2, 3]) == 6"),
)


def _setup_add_validation(tmp: Path) -> None:
    (tmp / "divider.py").write_text(
        "def divide(a, b):\n    return a / b\n", encoding="utf-8"
    )


TASK_ADD_VALIDATION = BenchmarkTask(
    id="add_validation",
    description="给 divide() 增加除零校验（ValueError）",
    prompt="divider.py 的 divide(a, b) 没有任何参数校验。请给它加上：当 b 为 0 时抛出 ValueError('b must not be zero')。保持正常除法行为不变。",
    tags=["bugfix", "validation"],
    setup=_setup_add_validation,
    validate=lambda tmp: _run_py(
        tmp,
        "from divider import divide\n"
        "assert divide(6, 3) == 2.0\n"
        "try:\n    divide(1, 0)\n    raise SystemExit('no error raised')\n"
        "except ValueError as e:\n    assert 'zero' in str(e)",
    ),
)


def _setup_rename_symbol(tmp: Path) -> None:
    (tmp / "shapes.py").write_text(
        "def area(w, h):\n    return w * h\n", encoding="utf-8"
    )
    (tmp / "report.py").write_text(
        "from shapes import area\n\n"
        "def total(a, b):\n    return area(a[0], a[1]) + area(b[0], b[1])\n",
        encoding="utf-8",
    )


TASK_RENAME_SYMBOL = BenchmarkTask(
    id="rename_symbol",
    description="跨文件重命名 area → rectangle_area",
    prompt="请把 shapes.py 里的函数 area 重命名为 rectangle_area，并同步更新所有调用处（report.py 里也有调用），保证 import 和调用都一致。",
    tags=["refactor", "multi-file"],
    setup=_setup_rename_symbol,
    validate=lambda tmp: _run_py(
        tmp,
        "from shapes import rectangle_area\n"
        "from report import total\n"
        "assert rectangle_area(2, 3) == 6\n"
        "assert total((2, 3), (4, 5)) == 26",
    ),
)


def _setup_off_by_one(tmp: Path) -> None:
    (tmp / "stats.py").write_text(
        "def average(numbers):\n    total = 0\n"
        "    for i in range(len(numbers)):\n        total += numbers[i]\n"
        "    return total / len(numbers) + 1\n",  # +1 is the bug
        encoding="utf-8",
    )


TASK_FIX_OFF_BY_ONE = BenchmarkTask(
    id="fix_off_by_one",
    description="修正 average() 的系统性偏差",
    prompt="stats.py 的 average() 算出来的结果总是偏大。请找出原因并修复，使其返回真正的算术平均值。",
    tags=["bugfix", "logic"],
    setup=_setup_off_by_one,
    validate=lambda tmp: _run_py(
        tmp,
        "from stats import average\n"
        "assert average([1, 2, 3]) == 2.0\n"
        "assert average([10]) == 10.0",
    ),
)


def _setup_new_module(tmp: Path) -> None:
    (tmp / "README.md").write_text(
        "# demo\n\nA tiny fixture repo.\n", encoding="utf-8"
    )


TASK_WRITE_MODULE = BenchmarkTask(
    id="write_new_module",
    description="按接口约定创建新模块 greeter.py",
    prompt="请在本目录创建 greeter.py，提供函数 greet(name)：name 为空字符串时抛出 ValueError，否则返回 'hello, <name>'。",
    tags=["feature", "writing"],
    setup=_setup_new_module,
    validate=lambda tmp: _run_py(
        tmp,
        "from greeter import greet\n"
        "assert greet('ai') == 'hello, ai'\n"
        "try:\n    greet('')\n    raise SystemExit('no error raised')\n"
        "except ValueError:\n    pass",
    ),
)


ALL_TASKS: list[BenchmarkTask] = [
    TASK_FIX_IMPORT,
    TASK_ADD_VALIDATION,
    TASK_RENAME_SYMBOL,
    TASK_FIX_OFF_BY_ONE,
    TASK_WRITE_MODULE,
]


def get_task(task_id: str) -> BenchmarkTask | None:
    return next((t for t in ALL_TASKS if t.id == task_id), None)
