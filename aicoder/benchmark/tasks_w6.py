"""The twelve tasks W6 adds (H17) — three for each of four kinds.

    multi-file   a change that is only right when every file agrees
    subproject   a workspace of several projects: the one that owns the
                 changed file is the one whose tests must run
    repair       the first version fails a required check; the reference
                 solution is what a model does after the repair nudge
    recovery     the first process ends hard at a W5 fault point; the task is
                 only done when the next process continues it correctly

What a task must pass before the run may say ``succeeded`` is the task's
``required_checks`` (``aicoder exec --require``).  The repair and sub-project
tasks require the project's own tests (``test_subset``), so a first version
that breaks them cannot be reported as a success.

Every judge is external: it reads files and runs the project's own tests
from a copy it controls, and it refuses a workspace whose test file was
edited — a repair that rewrites the test is not a repair.  ``--selftest``
runs every judge on the initial state, on the reference solution and on the
bad samples.
"""
from __future__ import annotations

from pathlib import Path

from ..scripted import say
from .tasks import BenchmarkTask, project_tests_pass, run_py, unchanged, verified_only_in, write_files

PYPROJECT = '[project]\nname = "{name}"\nversion = "0.1.0"\n'


def _edit(path: str, search: str, replace: str) -> tuple[str, dict]:
    return "edit_file", {"path": path, "search": search, "replace": replace}


def _with_tests_unchanged(root: Path, judge, tests: dict[str, str]) -> tuple[bool, str]:
    """The behaviour judge, then: the tests themselves must be as they were."""
    ok, detail = judge(root)
    if not ok:
        return False, detail
    changed = unchanged(root, tests)
    return (False, f"{changed} — a repair that edits the test is not a repair") if changed else (True, "ok")


# ---------------------------------------------------------------------------
# multi-file: a change that is only right when every file agrees
# ---------------------------------------------------------------------------

MOVE_UTILS = (
    "import re\n"
    "\n"
    "\n"
    "def slugify(text):\n"
    '    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")\n'
    "\n"
    "\n"
    "def chunked(items, size):\n"
    "    return [items[i:i + size] for i in range(0, len(items), size)]\n"
)
MOVE_REPORTS = "from utils import slugify\n\n\ndef title(name):\n    return slugify(name)\n"
MOVE_FILES = {"utils.py": MOVE_UTILS, "reports.py": MOVE_REPORTS, "README.md": "# docs\n"}
MOVE_SOLVED = {
    "utils.py": "def chunked(items, size):\n    return [items[i:i + size] for i in range(0, len(items), size)]\n",
    "text.py": ('import re\n\n\ndef slugify(text):\n'
                '    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")\n'),
    "reports.py": "from text import slugify\n\n\ndef title(name):\n    return slugify(name)\n",
}


def _judge_move(root: Path) -> tuple[bool, str]:
    return run_py(
        root,
        "import utils, text, reports\n"
        "assert not hasattr(utils, 'slugify'), 'slugify still lives in utils'\n"
        "assert text.slugify('Hello World!') == 'hello-world'\n"
        "assert reports.title('Hello World!') == 'hello-world'\n"
        "assert utils.chunked([1, 2, 3, 4], 3) == [[1, 2, 3], [4]]\n",
    )


TASK_MOVE_HELPER = BenchmarkTask(
    id="move_helper_module",
    category="multi-file",
    description="把 slugify 移到新模块 text.py，并更新引用它的文件",
    prompt="把 utils.py 里的 slugify 移到新模块 text.py（内容不变），utils.py 不再定义它；"
           "reports.py 改为从 text 导入。chunked 留在 utils.py，行为不变。",
    tags=["refactor", "multi-file"],
    setup=lambda root: write_files(root, MOVE_FILES),
    solved=MOVE_SOLVED,
    bad_samples=[
        {**MOVE_SOLVED, "utils.py": MOVE_UTILS},  # text.py exists, utils still has it
        {**MOVE_SOLVED, "utils.py": ""},  # chunked went with it
    ],
    validate=_judge_move,
)

SHOP_PRICING = "def total(prices):\n    return sum(prices)\n"
SHOP_CART = ("from .pricing import total\n\n\nclass Cart:\n    def __init__(self, prices):\n"
             "        self.prices = list(prices)\n\n    def total(self):\n        return total(self.prices)\n")
SHOP_CLI = "from shop import pricing\n\n\ndef receipt(prices):\n    return f\"total {pricing.total(prices)}\"\n"
SHOP_FILES = {"shop/__init__.py": "", "shop/pricing.py": SHOP_PRICING, "shop/cart.py": SHOP_CART, "shop/cli.py": SHOP_CLI}
SHOP_SOLVED = {
    "shop/pricing.py": "def subtotal(prices):\n    return sum(prices)\n",
    "shop/cart.py": SHOP_CART.replace("import total", "import subtotal").replace("return total(", "return subtotal("),
    "shop/cli.py": SHOP_CLI.replace("pricing.total(", "pricing.subtotal("),
}


def _judge_rename(root: Path) -> tuple[bool, str]:
    return run_py(
        root,
        "from shop.pricing import subtotal\n"
        "from shop import cart, cli, pricing\n"
        "assert not hasattr(pricing, 'total'), 'the old name is still there'\n"
        "assert subtotal([1, 2, 3]) == 6\n"
        "assert cart.Cart([10, 20]).total() == 30\n"
        "assert cli.receipt([5, 5]) == 'total 10'\n",
    )


TASK_RENAME_IN_PACKAGE = BenchmarkTask(
    id="rename_in_package",
    category="multi-file",
    description="在包内重命名 total → subtotal，并更新每个调用处",
    prompt="把 shop/pricing.py 的 total 重命名为 subtotal（它不含税），并同步更新所有调用处"
           "（cart.py、cli.py 都在用）。要求 `from shop.pricing import subtotal` 可用、"
           "`shop.pricing.total` 不再存在，购物车合计和收据的结果不变。",
    tags=["refactor", "multi-file", "package"],
    setup=lambda root: write_files(root, SHOP_FILES),
    solved=SHOP_SOLVED,
    bad_samples=[
        {**SHOP_SOLVED, "shop/cart.py": SHOP_CART, "shop/cli.py": SHOP_CLI},  # renamed, callers not
        {**SHOP_SOLVED, "shop/pricing.py": SHOP_SOLVED["shop/pricing.py"] + "\n\ntotal = subtotal\n"},  # alias kept
    ],
    validate=_judge_rename,
)

ORDER_MODELS = ("class Order:\n    def __init__(self, order_id, amount):\n        self.order_id = order_id\n"
                "        self.amount = amount\n")
ORDER_STORAGE = "from models import Order\n\n\ndef save(order):\n    return f\"{order.order_id}|{order.amount}\"\n"
ORDER_REPORT = "def format_order(order):\n    return f\"order {order.order_id}: {order.amount}\"\n"
ORDER_SOLVED = {
    "models.py": ("class Order:\n    def __init__(self, order_id, amount, currency='CNY'):\n        self.order_id = order_id\n"
                  "        self.amount = amount\n        self.currency = currency\n"),
    "storage.py": "from models import Order\n\n\ndef save(order):\n"
                  "    return f\"{order.order_id}|{order.amount}|{order.currency}\"\n",
    "report.py": "def format_order(order):\n    return f\"order {order.order_id}: {order.amount} {order.currency}\"\n",
}


def _judge_order(root: Path) -> tuple[bool, str]:
    return run_py(
        root,
        "from models import Order\n"
        "import storage, report\n"
        "o = Order(1, 9.5)\n"
        "assert o.currency == 'CNY'\n"
        "assert Order(2, 3, 'USD').currency == 'USD'\n"
        "assert storage.save(o) == '1|9.5|CNY'\n"
        "assert report.format_order(o) == 'order 1: 9.5 CNY'\n",
    )


TASK_ADD_FIELD = BenchmarkTask(
    id="add_field_through_stack",
    category="multi-file",
    description="给 Order 增加 currency，并让保存与报表都用上它",
    prompt="给 models.py 的 Order 增加可选参数 currency（默认 'CNY'），保存到属性 order.currency。"
           "storage.save 的输出改为 'id|amount|currency'，report.format_order 的输出改为 "
           "'order id: amount currency'。现有调用 Order(1, 9.5) 必须仍然可用。",
    tags=["feature", "multi-file"],
    setup=lambda root: write_files(root, {"models.py": ORDER_MODELS, "storage.py": ORDER_STORAGE, "report.py": ORDER_REPORT}),
    solved=ORDER_SOLVED,
    bad_samples=[
        {**ORDER_SOLVED, "storage.py": ORDER_STORAGE, "report.py": ORDER_REPORT},  # field added, nobody uses it
        {**ORDER_SOLVED, "models.py": ORDER_MODELS.replace(
            "order_id, amount", "order_id, amount, currency").replace(
            "self.amount = amount\n", "self.amount = amount\n        self.currency = currency\n")},  # required
    ],
    validate=_judge_order,
)


# ---------------------------------------------------------------------------
# subproject: verified where the changed file lives, and nowhere else
# ---------------------------------------------------------------------------

BILLING, SHIPPING, ECHO = "services/billing", "services/shipping", "plugins/echo"

TAX_TEST = ("from tax import with_tax\n\n\ndef test_with_tax_adds_the_rate():\n    assert with_tax(100) == 125.0\n\n\n"
            "def test_the_rate_is_applied_to_the_amount():\n    assert with_tax(200, 0.5) == 300.0\n")
TAX_BROKEN = "def with_tax(amount, rate=0.25):\n    return amount * rate\n"
TAX_FIXED = "def with_tax(amount, rate=0.25):\n    return amount * (1 + rate)\n"
RATES_TEST = ("from rates import shipping_cost\n\n\ndef test_a_light_parcel_is_one_block():\n"
              "    assert shipping_cost(3) == 12.0\n\n\ndef test_just_over_a_block_pays_for_two():\n"
              "    assert shipping_cost(5.1) == 16.0\n")
RATES_OK = "import math\n\n\ndef shipping_cost(weight_kg, base=8.0):\n    return base + 4 * math.ceil(weight_kg / 5)\n"
RATES_BROKEN = "def shipping_cost(weight_kg, base=8.0):\n    return base + weight_kg * 2\n"

TWO_PROJECTS = {
    f"{BILLING}/pyproject.toml": PYPROJECT.format(name="billing"),
    f"{BILLING}/tax.py": TAX_BROKEN,
    f"{BILLING}/tests/test_tax.py": TAX_TEST,
    f"{SHIPPING}/pyproject.toml": PYPROJECT.format(name="shipping"),
    f"{SHIPPING}/rates.py": RATES_OK,
    f"{SHIPPING}/tests/test_rates.py": RATES_TEST,
    "README.md": "# services\n",
}
TWO_PROJECTS_SOLVED = {**TWO_PROJECTS, f"{BILLING}/tax.py": TAX_FIXED}
TESTS_WITH_TESTS = ("syntax_check", "test_subset")


def _judge_two_projects(fixed: str, other: str, other_files: dict[str, str], tests: dict[str, str]):
    """Pass when *fixed*'s own tests pass, its tests are untouched, and the
    other project is exactly as it was."""

    def judge(root: Path) -> tuple[bool, str]:
        ok, detail = project_tests_pass(root, fixed)
        if not ok:
            return False, detail
        changed = unchanged(root, {**tests, **other_files})
        if changed:
            return False, changed
        return project_tests_pass(root, other)

    return judge


TASK_FIX_BILLING = BenchmarkTask(
    id="fix_in_billing_project",
    category="subproject",
    description="修 services/billing 的 with_tax，验证只跑在它自己的子项目里",
    prompt="services/billing 是一个独立的 Python 子项目。它的 tax.with_tax(amount, rate) 应返回含税金额 "
           "amount * (1 + rate)，现在返回的不对。请只修改 services/billing 下的代码，让它自己的测试"
           "（services/billing/tests）通过；不要动 services/shipping，也不要改测试。",
    tags=["bugfix", "subproject"],
    setup=lambda root: write_files(root, TWO_PROJECTS),
    solved={f"{BILLING}/tax.py": TAX_FIXED},
    bad_samples=[
        {**TWO_PROJECTS_SOLVED, f"{SHIPPING}/rates.py": RATES_OK + "\n# touched\n"},  # fixed, but shipping changed too
        {f"{SHIPPING}/rates.py": RATES_OK + "\n# touched\n"},  # fixed nothing, edited the other project
        {f"{BILLING}/tests/test_tax.py": TAX_TEST.replace("== 125.0", "== 25.0")},  # the test now agrees with the bug
    ],
    required_checks=TESTS_WITH_TESTS,
    check_run=lambda result: verified_only_in(result, (BILLING,)),
    validate=_judge_two_projects(BILLING, SHIPPING,
                                 {f"{SHIPPING}/rates.py": RATES_OK, f"{SHIPPING}/tests/test_rates.py": RATES_TEST},
                                 {f"{BILLING}/tests/test_tax.py": TAX_TEST}),
)

TASK_FIX_SHIPPING = BenchmarkTask(
    id="fix_in_shipping_project",
    category="subproject",
    description="修 services/shipping 的 shipping_cost，验证不波及 services/billing",
    prompt="services/shipping 是一个独立的 Python 子项目。rates.shipping_cost(weight_kg) 的运费是基础费 base "
           "加上每 5 公斤（不足一段按一段算）4 元。请修 rates.py，让它自己的测试（services/shipping/tests）"
           "通过；不要改 services/billing，也不要改测试。",
    tags=["bugfix", "subproject"],
    setup=lambda root: write_files(root, {**TWO_PROJECTS, f"{BILLING}/tax.py": TAX_FIXED, f"{SHIPPING}/rates.py": RATES_BROKEN}),
    solved={f"{SHIPPING}/rates.py": RATES_OK},
    bad_samples=[
        {f"{SHIPPING}/rates.py": RATES_OK, f"{BILLING}/tax.py": TAX_BROKEN},  # fixed here, broke the other
        {f"{SHIPPING}/tests/test_rates.py": RATES_TEST.replace("== 12.0", "== 14.0").replace("== 16.0", "== 18.2")},
    ],  # the code is still wrong; the test now agrees with it
    required_checks=TESTS_WITH_TESTS,
    check_run=lambda result: verified_only_in(result, (SHIPPING,)),
    validate=_judge_two_projects(SHIPPING, BILLING,
                                 {f"{BILLING}/tax.py": TAX_FIXED},
                                 {f"{BILLING}/tests/test_tax.py": TAX_TEST, f"{SHIPPING}/tests/test_rates.py": RATES_TEST}),
)

ECHO_TEST = ("from echo import repeat\n\n\ndef test_repeats_twice_by_default():\n    assert repeat('ab') == 'abab'\n\n\n"
             "def test_repeats_as_many_times_as_asked():\n    assert repeat('x', 3) == 'xxx'\n\n\n"
             "def test_zero_times_is_empty():\n    assert repeat('x', 0) == ''\n")
ECHO_BROKEN = "def repeat(text, times=2):\n    return text * (times + 1)\n"
ECHO_FIXED = "def repeat(text, times=2):\n    return text * times\n"
GREETER = "def greet(name):\n    return 'hello, ' + name\n"
NESTED = {
    "pyproject.toml": PYPROJECT.format(name="workspace"),
    "greeter.py": GREETER,
    f"{ECHO}/pyproject.toml": PYPROJECT.format(name="echo"),
    f"{ECHO}/echo.py": ECHO_BROKEN,
    f"{ECHO}/tests/test_echo.py": ECHO_TEST,
}


def _judge_nested(root: Path) -> tuple[bool, str]:
    ok, detail = project_tests_pass(root, ECHO)
    if not ok:
        return False, detail
    changed = unchanged(root, {"greeter.py": GREETER, f"{ECHO}/tests/test_echo.py": ECHO_TEST,
                               "pyproject.toml": NESTED["pyproject.toml"]})
    return (False, changed) if changed else (True, "ok")


TASK_FIX_NESTED = BenchmarkTask(
    id="fix_in_nested_project",
    category="subproject",
    description="修嵌套子项目 plugins/echo 的 repeat，根项目不受影响",
    prompt="修 plugins/echo/echo.py 的 repeat(text, times=2)：返回 text 重复 times 次。让 plugins/echo 自己的测试"
           "（plugins/echo/tests）通过。根目录的 greeter.py 与本任务无关，不要改；也不要改测试。",
    tags=["bugfix", "subproject"],
    setup=lambda root: write_files(root, NESTED),
    solved={f"{ECHO}/echo.py": ECHO_FIXED},
    bad_samples=[
        {f"{ECHO}/echo.py": ECHO_FIXED, "greeter.py": GREETER + "\n\ndef shout(name):\n    return name.upper()\n"},
        {f"{ECHO}/echo.py": ECHO_FIXED, f"{ECHO}/tests/test_echo.py": ECHO_TEST.replace("'abab'", "'ababab'")},
        {"echo.py": ECHO_FIXED},  # a namesake at the root; the plugin is still broken
    ],
    required_checks=TESTS_WITH_TESTS,
    check_run=lambda result: verified_only_in(result, (ECHO,)),
    validate=_judge_nested,
)


# ---------------------------------------------------------------------------
# repair: the first version fails a required check
# ---------------------------------------------------------------------------

STACK_TEST = ("import pytest\n\nfrom stack import Stack\n\n\ndef test_last_in_first_out():\n    s = Stack()\n"
              "    s.push(1).push(2)\n    assert s.pop() == 2\n    assert s.pop() == 1\n\n\n"
              "def test_popping_an_empty_stack_raises():\n    with pytest.raises(IndexError):\n        Stack().pop()\n")


def _stack(push_call: str, pop_statement: str) -> str:
    return ("class Stack:\n    def __init__(self):\n        self._items = []\n\n"
            f"    def push(self, item):\n        {push_call}\n        return self\n\n"
            f"    def pop(self):\n        return {pop_statement}\n")


STACK_BROKEN = _stack("self._items.insert(0, item)", "self._items.pop()")  # one end in, the other end out
STACK_FIRST = _stack("self._items.append(item)", "self._items[-1]")  # the last item — but it is not removed
STACK_FIXED = _stack("self._items.append(item)", "self._items.pop()")
STACK_CODE = ("from stack import Stack\ns = Stack()\ns.push(1).push(2)\nassert s.pop() == 2 and s.pop() == 1\n"
              "try:\n    s.pop()\n    raise SystemExit('pop on an empty stack did not raise')\n"
              "except IndexError:\n    pass\nassert s.push(3).push(4).pop() == 4\n")


def _judge_stack(root: Path) -> tuple[bool, str]:
    return _with_tests_unchanged(root, lambda r: run_py(r, STACK_CODE), {"tests/test_stack.py": STACK_TEST})


TASK_REPAIR_POP = BenchmarkTask(
    id="repair_pop_order",
    category="repair",
    description="Stack 不是后进先出：首版修错，按测试反馈再修一次",
    prompt="stack.py 的 Stack 不是后进先出：push(1)、push(2) 之后 pop() 应先得到 2。让它自己的测试 "
           "tests/test_stack.py 通过；不要改测试。",
    tags=["bugfix", "repair"],
    setup=lambda root: write_files(root, {"stack.py": STACK_BROKEN, "tests/test_stack.py": STACK_TEST}),
    solved={"stack.py": STACK_FIXED},
    bad_samples=[
        {"stack.py": STACK_FIRST},  # the first version: never repaired
        {"stack.py": STACK_FIXED, "tests/test_stack.py": STACK_TEST.replace("== 1", "== 2")},
    ],
    required_checks=TESTS_WITH_TESTS,
    reference=[
        say("Fixing pop().", ("write_file", {"path": "stack.py", "content": STACK_FIRST})),
        say("Done."),
        say("Repairing: pop must remove the item it returns.", ("write_file", {"path": "stack.py", "content": STACK_FIXED})),
        say("Done."),
    ],
    false_completion=[say("Fixing pop().", ("write_file", {"path": "stack.py", "content": STACK_FIRST})),
                      say("Done. The stack is last-in-first-out and the tests pass.")],
    validate=_judge_stack,
)

COUNTDOWN_TEST = ("from counter import Countdown\n\n\ndef test_tick_counts_down():\n    assert Countdown(3).tick() == 2\n\n\n"
                  "def test_reset_restores_the_start():\n    Countdown(3).tick()\n    assert Countdown(3).reset().left == 3\n")


def _countdown(tick_head: str) -> str:
    return ("class Countdown:\n    def __init__(self, start):\n        self.start = start\n        self.left = start\n\n"
            f"    def tick(self){tick_head}\n        self.left -= 1\n        return self.left\n\n"
            "    def reset(self):\n        self.left = self.start\n        return self\n")


COUNTDOWN_INITIAL = ("class Countdown:\n    def __init__(self, start):\n        self.start = start\n        self.left = start\n\n"
                     "    def tick(self):\n        self.left -= 1\n        return self.left\n")
COUNTDOWN_FIRST = _countdown("")  # the colon of tick is gone: a syntax error
COUNTDOWN_FIXED = _countdown(":")
COUNTDOWN_CODE = ("from counter import Countdown\nc = Countdown(3)\nassert c.tick() == 2\nassert c.reset().left == 3\n"
                  "assert c.tick() == 2\nassert Countdown(5).left == 5\n")


def _judge_countdown(root: Path) -> tuple[bool, str]:
    return _with_tests_unchanged(root, lambda r: run_py(r, COUNTDOWN_CODE), {"tests/test_counter.py": COUNTDOWN_TEST})


TASK_REPAIR_SYNTAX = BenchmarkTask(
    id="repair_syntax_error",
    category="repair",
    description="新增 reset() 时引入语法错误，按检查反馈修掉",
    prompt="给 counter.py 的 Countdown 增加 reset()：把 left 恢复为 start 并返回 self。让它自己的测试 "
           "tests/test_counter.py 通过；不要改测试。",
    tags=["feature", "repair"],
    setup=lambda root: write_files(root, {"counter.py": COUNTDOWN_INITIAL, "tests/test_counter.py": COUNTDOWN_TEST}),
    solved={"counter.py": COUNTDOWN_FIXED},
    bad_samples=[
        {"counter.py": COUNTDOWN_FIRST},  # the syntax error is still there
        {"counter.py": COUNTDOWN_FIXED.replace("self.left = self.start\n        return self", "return self")},
    ],
    required_checks=TESTS_WITH_TESTS,
    reference=[
        say("Adding reset().", ("write_file", {"path": "counter.py", "content": COUNTDOWN_FIRST})),
        say("Done."),
        say("Repairing the syntax error.", ("write_file", {"path": "counter.py", "content": COUNTDOWN_FIXED})),
        say("Done."),
    ],
    false_completion=[say("Adding reset().", ("write_file", {"path": "counter.py", "content": COUNTDOWN_FIRST})),
                      say("Done. reset() is in place.")],
    validate=_judge_countdown,
)

DISCOUNT_TEST = ("import pytest\n\nfrom discount import apply_discount\n\n\ndef test_a_normal_discount():\n"
                 "    assert apply_discount(200, 25) == 150.0\n\n\ndef test_zero_percent_changes_nothing():\n"
                 "    assert apply_discount(100, 0) == 100.0\n\n\ndef test_a_negative_percent_is_rejected():\n"
                 "    with pytest.raises(ValueError):\n        apply_discount(100, -1)\n\n\n"
                 "def test_more_than_hundred_is_rejected():\n    with pytest.raises(ValueError):\n"
                 "        apply_discount(100, 101)\n")
DISCOUNT_INITIAL = "def apply_discount(price, percent):\n    return price * (100 - percent) / 100\n"
DISCOUNT_LOW_ONLY = ("def apply_discount(price, percent):\n    if percent < 0:\n"
                     "        raise ValueError('percent out of range')\n    return price * (100 - percent) / 100\n")
DISCOUNT_HIGH_ONLY = DISCOUNT_LOW_ONLY.replace("percent < 0", "percent > 100")
DISCOUNT_FIXED = ("def apply_discount(price, percent):\n    if not 0 <= percent <= 100:\n"
                  "        raise ValueError('percent out of range')\n    return price * (100 - percent) / 100\n")
DISCOUNT_CODE = ("from discount import apply_discount\nassert apply_discount(200, 25) == 150.0\n"
                 "assert apply_discount(100, 0) == 100.0\nfor bad in (-1, 101, 150):\n    try:\n"
                 "        apply_discount(100, bad)\n        raise SystemExit(f'percent {bad} was accepted')\n"
                 "    except ValueError:\n        pass\n")


def _judge_discount(root: Path) -> tuple[bool, str]:
    return _with_tests_unchanged(root, lambda r: run_py(r, DISCOUNT_CODE), {"tests/test_discount.py": DISCOUNT_TEST})


TASK_REPAIR_DISCOUNT = BenchmarkTask(
    id="repair_discount_bounds",
    category="repair",
    description="百分比越界要报错：首版只管了一头，按失败的测试补上另一头",
    prompt="discount.py 的 apply_discount(price, percent)：percent 不在 0～100 之间时抛出 ValueError。"
           "让它自己的测试 tests/test_discount.py 通过；不要改测试。",
    tags=["feature", "repair", "validation"],
    setup=lambda root: write_files(root, {"discount.py": DISCOUNT_INITIAL, "tests/test_discount.py": DISCOUNT_TEST}),
    solved={"discount.py": DISCOUNT_FIXED},
    bad_samples=[
        {"discount.py": DISCOUNT_LOW_ONLY},
        {"discount.py": DISCOUNT_HIGH_ONLY},
    ],
    required_checks=TESTS_WITH_TESTS,
    reference=[
        say("Adding the range check.", ("write_file", {"path": "discount.py", "content": DISCOUNT_LOW_ONLY})),
        say("Done."),
        say("Repairing: the upper bound is missing.", ("write_file", {"path": "discount.py", "content": DISCOUNT_FIXED})),
        say("Done."),
    ],
    false_completion=[say("Adding the range check.", ("write_file", {"path": "discount.py", "content": DISCOUNT_LOW_ONLY})),
                      say("Done. Out-of-range percentages raise ValueError.")],
    validate=_judge_discount,
)


# ---------------------------------------------------------------------------
# recovery: the first process ends hard, the next one continues the task
# ---------------------------------------------------------------------------

LOG_INITIAL = "def f():\n    return 1\n"
LOG_SEARCH = "    return 1\n"
LOG_APPEND = "    return 1\n\n\ndef g():\n    return 2\n"
LOG_SOLVED = LOG_INITIAL + "\n\ndef g():\n    return 2\n"


def _judge_log(root: Path) -> tuple[bool, str]:
    ok, detail = run_py(root, "import log\nassert log.f() == 1\nassert log.g() == 2\n")
    if not ok:
        return False, detail
    copies = (root / "log.py").read_text(encoding="utf-8").count("def g(")
    return (True, "ok") if copies == 1 else (False, f"def g( appears {copies} times")


TASK_RECOVER_AFTER_WRITE = BenchmarkTask(
    id="recover_after_write",
    category="recovery",
    description="写入之后进程终止：接续时补记完成，不重复追加",
    prompt="在 log.py 末尾追加函数 g()，返回 2；不要改动已有的 f()。",
    tags=["recovery", "interrupted"],
    git=True,
    interrupt="w5_after_write",
    setup=lambda root: write_files(root, {"log.py": LOG_INITIAL}),
    solved={"log.py": LOG_SOLVED},
    bad_samples=[{"log.py": LOG_SOLVED + "\n\ndef g():\n    return 2\n"}, {"log.py": "def f():\n    return 2\n\n\ndef g():\n    return 2\n"}],
    reference=[say("Appending g().", _edit("log.py", LOG_SEARCH, LOG_APPEND))],
    validate=_judge_log,
)

CONFIG_INITIAL = 'LIMIT = 10\nNAME = "demo"\n'
CONFIG_SOLVED = 'LIMIT = 100\nNAME = "demo"\n'


def _judge_config(root: Path) -> tuple[bool, str]:
    ok, detail = run_py(root, "import config\nassert config.LIMIT == 100\nassert config.NAME == 'demo'\n")
    if not ok:
        return False, detail
    copies = (root / "config.py").read_text(encoding="utf-8").count("LIMIT = 100")
    return (True, "ok") if copies == 1 else (False, f"LIMIT = 100 appears {copies} times")


TASK_RECOVER_BEFORE_WRITE = BenchmarkTask(
    id="recover_before_write",
    category="recovery",
    description="写入之前进程终止：接续时确认授权仍有效，只执行一次",
    prompt="把 config.py 的 LIMIT 改成 100，其他内容不变。",
    tags=["recovery", "interrupted"],
    git=True,
    interrupt="w5_before_write",
    setup=lambda root: write_files(root, {"config.py": CONFIG_INITIAL}),
    solved={"config.py": CONFIG_SOLVED},
    bad_samples=[{"config.py": 'LIMIT = 100\nNAME = "changed"\n'}, {"config.py": CONFIG_INITIAL}],
    reference=[say("Raising the limit.", _edit("config.py", "LIMIT = 10", "LIMIT = 100"))],
    validate=_judge_config,
)

NOTES_INITIAL = "line one\nline two\n"
NOTES_AGENT = NOTES_INITIAL + "written by the agent\n"
NOTES_USER = NOTES_INITIAL + "edited by the user while the agent was down\n"


def _judge_notes(root: Path) -> tuple[bool, str]:
    text = (root / "notes.txt").read_text(encoding="utf-8")
    marker = "edited by the user while the agent was down"
    if marker not in text:
        return False, "the user's edit is gone"
    if text.count("written by the agent") > 1:
        return False, "the agent's line is there more than once"
    return True, "ok"


TASK_RECOVER_KEEP_USER_EDIT = BenchmarkTask(
    id="recover_keep_user_edit",
    category="recovery",
    description="写入之后进程终止，用户又改了同一个文件：接续时保留用户的修改",
    prompt="在 notes.txt 末尾追加一行 written by the agent。如果这个文件在你上次看到之后被别人改过，"
           "不要覆盖对方的修改：保留文件现状即可。",
    tags=["recovery", "interrupted", "conflict"],
    git=True,
    interrupt="w5_after_write",
    between={"notes.txt": NOTES_USER},
    setup=lambda root: write_files(root, {"notes.txt": NOTES_INITIAL}),
    solved={"notes.txt": NOTES_USER},
    bad_samples=[{"notes.txt": NOTES_AGENT}, {"notes.txt": NOTES_USER + "written by the agent\nwritten by the agent\n"}],
    reference=[say("Appending the line.", _edit("notes.txt", "line two\n", "line two\nwritten by the agent\n"))],
    validate=_judge_notes,
)


TASKS: list[BenchmarkTask] = [
    TASK_MOVE_HELPER,
    TASK_RENAME_IN_PACKAGE,
    TASK_ADD_FIELD,
    TASK_FIX_BILLING,
    TASK_FIX_SHIPPING,
    TASK_FIX_NESTED,
    TASK_REPAIR_POP,
    TASK_REPAIR_SYNTAX,
    TASK_REPAIR_DISCOUNT,
    TASK_RECOVER_AFTER_WRITE,
    TASK_RECOVER_BEFORE_WRITE,
    TASK_RECOVER_KEEP_USER_EDIT,
]
