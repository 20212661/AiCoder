"""Benchmark tasks — fixed coding tasks with deterministic validators.

Each task stages a tiny fixture repository, gives the agent a natural-language
prompt, and validates the outcome with a script — never by inspecting the
agent's transcript. Validators run ``python`` inside the fixture directory, so
they exercise the real artifact, and they must pass on the solved fixture and
fail on the broken one (covered by the harness tests).
"""
from __future__ import annotations

import os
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
    """Run a python one-liner inside *tmp*; pass on exit 0.

    Timeouts (e.g. fixtures with infinite-loop bugs the agent failed to
    fix) count as validation failure, not a harness crash. Stale
    ``__pycache__`` is cleared and disabled: a fixed-up source whose size
    and mtime match the broken original would otherwise validate the OLD
    bytecode (bit the fix_max_min fixture — min/max swap is size-neutral).
    """
    import shutil

    pycache = tmp / "__pycache__"
    if pycache.is_dir():
        shutil.rmtree(pycache, ignore_errors=True)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    try:
        proc = subprocess.run(
            ["python", "-c", code],
            cwd=str(tmp),
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return False, "validator timed out after 30s (possible infinite loop)"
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


# ---------------------------------------------------------------------------
# v0.10 expansion — 15 additional tasks (ids 6..20)
# ---------------------------------------------------------------------------

TASK_FIX_LOOP_BOUND = BenchmarkTask(
    id="fix_loop_bound",
    description="修复 while 循环缺自增导致的死循环",
    prompt="counter.py 的 count_up(n) 有 bug：调用 count_up(3) 会永远不结束。请修复，使其返回 [1, 2, ..., n]。",
    tags=["bugfix", "loop"],
    setup=lambda tmp: (tmp / "counter.py").write_text(
        "def count_up(n):\n    out = []\n    i = 1\n    while i <= n:\n        out.append(i)\n    return out\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp, "import counter\nassert counter.count_up(3) == [1, 2, 3]\nassert counter.count_up(1) == [1]",
    ),
)

TASK_FIX_STRING_CONCAT = BenchmarkTask(
    id="fix_string_concat",
    description="修复 str 与 int 拼接崩溃",
    prompt="label.py 的 make_label(name, count) 在调用时崩溃（TypeError）。请修复，使其返回 'name x count' 形式，如 make_label('a', 3) == 'a x 3'。",
    tags=["bugfix", "typing"],
    setup=lambda tmp: (tmp / "label.py").write_text(
        "def make_label(name, count):\n    return name + ' x ' + count\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp, "from label import make_label\nassert make_label('a', 3) == 'a x 3'",
    ),
)

TASK_FIX_EXCEPTION_TYPE = BenchmarkTask(
    id="fix_exception_type",
    description="捕获范围过宽，掩盖真实错误",
    prompt="safe_div.py 的 divide 捕获所有异常并返回 None，这掩盖了非除零的其他 bug。请改为只捕获 ZeroDivisionError，除零时返回 None，正常时返回商。",
    tags=["bugfix", "exception"],
    setup=lambda tmp: (tmp / "safe_div.py").write_text(
        "def divide(a, b):\n    try:\n        return a / b\n    except Exception:\n        return None\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from safe_div import divide\n"
        "assert divide(6, 3) == 2.0\nassert divide(1, 0) is None\n"
        "try:\n    divide(1, 'x')\n    raise SystemExit('should raise TypeError')\n"
        "except TypeError:\n    pass",
    ),
)

TASK_FIX_MUTABLE_DEFAULT = BenchmarkTask(
    id="fix_mutable_default",
    description="可变默认参数在调用间共享状态",
    prompt="bag.py 的 add_item 有经典的可变默认参数 bug：两次调用共享同一个 list。请修复，使每次缺省调用都从空 list 开始，返回本次加入后的全部元素。",
    tags=["bugfix", "pitfall"],
    setup=lambda tmp: (tmp / "bag.py").write_text(
        "def add_item(item, items=[]):\n    items.append(item)\n    return items\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from bag import add_item\n"
        "assert add_item('a') == ['a']\nassert add_item('b') == ['b']  # 不含上一次的 'a'",
    ),
)

TASK_FIX_DICT_GET = BenchmarkTask(
    id="fix_dict_get",
    description="dict.get 默认值语义用错",
    prompt="settings.py 的 get_port 返回错误结果：键不存在时应返回 8000，但 raise_if_missing 标志为 True 时应抛 KeyError 而不是返回默认值。请实现这个语义。",
    tags=["feature", "dict"],
    setup=lambda tmp: (tmp / "settings.py").write_text(
        "DEFAULTS = {'host': 'localhost'}\n\n"
        "def get_port(key, raise_if_missing=False):\n"
        "    return DEFAULTS.get(key, 8000)\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from settings import get_port\n"
        "assert get_port('host') == 'localhost'\n"
        "assert get_port('port') == 8000\n"
        "try:\n    get_port('port', raise_if_missing=True)\n    raise SystemExit('should raise')\n"
        "except KeyError:\n    pass",
    ),
)

TASK_FIX_SLICE = BenchmarkTask(
    id="fix_slice_bound",
    description="切片边界错误丢最后一个元素",
    prompt="pager.py 的 first_page(items) 本应返回前 10 个元素，实际只返回 9 个。请修复。",
    tags=["bugfix", "slice"],
    setup=lambda tmp: (tmp / "pager.py").write_text(
        "def first_page(items):\n    return items[:9]\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from pager import first_page\n"
        "data = list(range(25))\n"
        "assert first_page(data) == list(range(10))\n"
        "assert first_page([1, 2]) == [1, 2]",
    ),
)

TASK_FIX_CONDITIONAL = BenchmarkTask(
    id="fix_conditional",
    description="资格判断条件写反",
    prompt="gate.py 的 is_adult(age) 条件写反了：应该 age >= 18 返回 True。请修复（is_adult(18) 必须为 True）。",
    tags=["bugfix", "logic"],
    setup=lambda tmp: (tmp / "gate.py").write_text(
        "def is_adult(age):\n    return age < 18\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from gate import is_adult\nassert is_adult(18) is True\nassert is_adult(17) is False\nassert is_adult(99) is True",
    ),
)

TASK_ADD_KEYWORD_ARG = BenchmarkTask(
    id="add_keyword_arg",
    description="给现有函数加带默认值的关键字参数",
    prompt="shout.py 的 shout(text) 目前只返回大写。请给它加一个可选关键字参数 suffix（默认 '!'），返回 大写文本 + suffix。保持原调用方式兼容。",
    tags=["feature", "signature"],
    setup=lambda tmp: (tmp / "shout.py").write_text(
        "def shout(text):\n    return text.upper()\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from shout import shout\nassert shout('hi') == 'HI!'\nassert shout('hi', suffix='?') == 'HI?'\nassert shout('hi', suffix='') == 'HI'",
    ),
)

TASK_FIX_FSTRING = BenchmarkTask(
    id="fix_fstring",
    description="f-string 忘写 f 前缀",
    prompt="fmt.py 的 greet 想输出 'Hello, <name>!' 但变量没有被插值。请修复。",
    tags=["bugfix", "format"],
    setup=lambda tmp: (tmp / "fmt.py").write_text(
        "def greet(name):\n    return 'Hello, {name}!'\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp, "from fmt import greet\nassert greet('Ada') == 'Hello, Ada!'",
    ),
)

TASK_FIX_MISSING_RETURN = BenchmarkTask(
    id="fix_missing_return",
    description="计算了结果但忘了 return",
    prompt="calc.py 的 double(x) 算出了结果却忘了返回。请修复，double(4) 应为 8。",
    tags=["bugfix", "return"],
    setup=lambda tmp: (tmp / "calc.py").write_text(
        "def double(x):\n    result = x * 2\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp, "from calc import double\nassert double(4) == 8\nassert double(0) == 0",
    ),
)

TASK_DEDUPE_LIST = BenchmarkTask(
    id="dedupe_list",
    description="实现保序去重函数",
    prompt="请在本目录创建 dedupe.py，实现 dedupe(items)：返回去重后的新列表，保持元素首次出现的顺序。不要修改入参。",
    tags=["feature", "writing"],
    setup=lambda tmp: (tmp / "README.md").write_text("# fixture\n", encoding="utf-8"),
    validate=lambda tmp: _run_py(
        tmp,
        "from dedupe import dedupe\n"
        "src = [3, 1, 3, 2, 1]\n"
        "out = dedupe(src)\n"
        "assert out == [3, 1, 2]\nassert src == [3, 1, 3, 2, 1]\nassert dedupe([]) == []",
    ),
)

TASK_FIX_CLASS_ATTR = BenchmarkTask(
    id="fix_class_attribute",
    description="计数器写成了共享类属性",
    prompt="counter2.py 的 Counter 把 count 放在了类属性上，所有实例共享计数。请修复为每个实例独立计数从 0 开始。",
    tags=["bugfix", "class"],
    setup=lambda tmp: (tmp / "counter2.py").write_text(
        "class Counter:\n    count = 0\n\n    def increment(self):\n"
        "        Counter.count += 1\n        return self.count\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from counter2 import Counter\n"
        "a = Counter(); b = Counter()\n"
        "assert a.increment() == 1\nassert b.increment() == 1  # b 不受 a 影响\nassert a.increment() == 2",
    ),
)

TASK_FIX_STRIP = BenchmarkTask(
    id="fix_strip",
    description="strip 的字符集参数用错",
    prompt="clean.py 的 clean 想去掉两端的 '0' 字符和空白，但实现有误（clean('00ab0') 应为 'ab'，clean('  x ') 应为 'x'）。请修复。",
    tags=["bugfix", "string"],
    setup=lambda tmp: (tmp / "clean.py").write_text(
        "def clean(s):\n    return s.strip(' ')\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from clean import clean\n"
        "assert clean('00ab0') == 'ab'\nassert clean('  x ') == 'x'\nassert clean('0 0y 0') == 'y'",
    ),
)

TASK_FIX_MAX_MIN = BenchmarkTask(
    id="fix_max_min",
    description="最高/最低分取值用反",
    prompt="scores.py 的 best 和 worst 把 max/min 用反了。请修复：best 返回最高分，worst 返回最低分。",
    tags=["bugfix", "builtin"],
    setup=lambda tmp: (tmp / "scores.py").write_text(
        "def best(scores):\n    return min(scores)\n\n\ndef worst(scores):\n    return max(scores)\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from scores import best, worst\n"
        "data = [70, 95, 60]\nassert best(data) == 95\nassert worst(data) == 60",
    ),
)

TASK_REVERSE_RANGE = BenchmarkTask(
    id="countdown_range",
    description="倒计时序列生成方向错误",
    prompt="seq.py 的 countdown(n) 应返回 [n, n-1, ..., 1]，现在返回的是升序。请修复（countdown(3) == [3, 2, 1]，countdown(1) == [1]）。",
    tags=["bugfix", "range"],
    setup=lambda tmp: (tmp / "seq.py").write_text(
        "def countdown(n):\n    return list(range(1, n + 1))\n",
        encoding="utf-8",
    ),
    validate=lambda tmp: _run_py(
        tmp,
        "from seq import countdown\nassert countdown(3) == [3, 2, 1]\nassert countdown(1) == [1]",
    ),
)


ALL_TASKS: list[BenchmarkTask] = [
    TASK_FIX_IMPORT,
    TASK_ADD_VALIDATION,
    TASK_RENAME_SYMBOL,
    TASK_FIX_OFF_BY_ONE,
    TASK_WRITE_MODULE,
    TASK_FIX_LOOP_BOUND,
    TASK_FIX_STRING_CONCAT,
    TASK_FIX_EXCEPTION_TYPE,
    TASK_FIX_MUTABLE_DEFAULT,
    TASK_FIX_DICT_GET,
    TASK_FIX_SLICE,
    TASK_FIX_CONDITIONAL,
    TASK_ADD_KEYWORD_ARG,
    TASK_FIX_FSTRING,
    TASK_FIX_MISSING_RETURN,
    TASK_DEDUPE_LIST,
    TASK_FIX_CLASS_ATTR,
    TASK_FIX_STRIP,
    TASK_FIX_MAX_MIN,
    TASK_REVERSE_RANGE,
]


def get_task(task_id: str) -> BenchmarkTask | None:
    return next((t for t in ALL_TASKS if t.id == task_id), None)
