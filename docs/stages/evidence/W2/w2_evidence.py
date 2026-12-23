"""W2 evidence generator — decision table, terminal-result samples, git diffs.

Regenerates everything under ``cases/`` from the real runtime (scripted
model, real tools / verifier / git), using the same scenarios as
``aicoder/tests/test_completion.py``.  Run from the repo root:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W2\\w2_evidence.py

Private paths are masked in every artifact.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.getcwd())

from aicoder.exceptions import LLMError  # noqa: E402
from aicoder.harness.completion import CompletionPolicy, RunView, evaluate_completion  # noqa: E402
from aicoder.runners import _run_registry, _runner_registry  # noqa: E402
from aicoder.tests import run_harness as h  # noqa: E402
from aicoder.tests.conftest import FakeIO, make_tool_call_xml  # noqa: E402
from aicoder.tests.test_completion import FAIL, FIX_CALC, PASS, REFUSED, check, view  # noqa: E402

OUT = Path("docs/stages/evidence/W2")
BREAKER = "open('calc.py', 'w').write('def add(:\\n')\n"
USER = SimpleNamespace(home=os.path.expanduser("~"), user=os.environ.get("USERNAME", ""),
                       repo=os.getcwd(), exe=sys.executable)


def mask(text: str, tmp) -> str:
    tmp = str(tmp)
    for raw, token in [
        (USER.exe, "<python>"),
        (USER.home, "<home>"),
        (USER.repo, "<repo>"),
        (tmp, "<tmp>"),
    ]:
        if raw:
            text = text.replace(raw, token).replace(raw.replace("\\", "/"), token)
            text = text.replace(raw.replace("\\", "\\\\"), token)
    if USER.user and len(USER.user) >= 3:
        text = text.replace("pytest-of-" + USER.user, "pytest-of-<user>").replace(USER.user, "<user>")
    return text


def git_view(root) -> dict:
    def g(*args):
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
        return (out.stdout + out.stderr).strip()
    return {"log": g("log", "--oneline"), "status": g("status", "--short"), "diff": g("diff")}


def snapshot(coder, result, tmp, *, root=None, git_before=None, extra=None) -> dict:
    root = Path(root) if root else Path(coder.root)
    payload = {
        "status": result.status,
        "finish_reason": result.finish_reason,
        "reason": result.reason,
        "final_response": result.final_response,
        "changed_files": result.changed_files,
        "unresolved_changes": result.unresolved_changes,
        "checks": result.checks,
        "unmet": result.unmet,
        "rejected": result.rejected,
        "commit": result.commit,
        "commit_skipped": result.commit_skipped,
        "usage": result.usage.to_dict(),
        "error": result.error,
    }
    kinds = []
    for e in h.events(root, coder.session_id):
        kind = e["kind"]
        if kind == "verification_result":
            p = e["payload"]
            kind = f"{kind}:{p.get('task_id')}:{p.get('status')}"
        kinds.append(kind)
    payload["event_kinds"] = kinds
    payload["terminal_events"] = len(h.finished(root, coder.session_id))
    payload["cli_lines"] = [line for line in coder.io.outputs if line.startswith("[run]")]
    payload["warnings"] = list(coder.io.warnings)
    if git_before is not None:
        payload["git_before"] = git_before
        payload["git_after"] = git_view(root)
    if extra:
        payload.update(extra)
    return json.loads(mask(json.dumps(payload, ensure_ascii=False), tmp))


def save(name: str, payload: dict) -> None:
    (OUT / "cases").mkdir(parents=True, exist_ok=True)
    (OUT / "cases" / f"{name}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def decision_table() -> None:
    rows = [
        ("只读问答已回答", dict(expect_change=False, changed_files={}, on_disk={}), []),
        ("明确要求改代码却没有有效修改（还可继续）", dict(changed_files={}, on_disk={}), []),
        ("明确要求改代码却没有有效修改（提醒已用完）", dict(changed_files={}, on_disk={}, nudges_used=1), []),
        ("最终版本全部必需检查通过", {}, [PASS]),
        ("缺失验证环境", {}, [REFUSED]),
        ("无法确定变更范围", dict(unresolved_changes=1), [PASS]),
        ("必需检查失败且可修复", {}, [FAIL]),
        ("必需检查失败超过修复上限", dict(repair_rounds=3), [FAIL]),
        ("关键操作被拒绝", dict(rejections=[{"tool_name": "write_file", "reason": "User rejected", "by": "user"}]), []),
        ("预算用完", dict(model_finished=False, loops_used=5), [PASS]),
        ("用户取消", dict(cancelled=True), []),
        ("不可恢复失败", dict(error="LLM API down"), []),
        ("文件在检查之后又被改（证据失效）", dict(on_disk={"calc.py": "v3"}), [PASS]),
    ]
    lines = [
        "# W2 状态决策表",
        "",
        "由 `evaluate_completion` 对固定的 `RunView` 快照求值生成（`w2_evidence.py`），与 "
        "`aicoder/tests/test_completion.py::test_decision_table` 同一组输入。",
        "",
        "| 场景 | status | finish_reason | 说明 | 给模型的消息 |",
        "|---|---|---|---|---|",
    ]
    for title, kw, checks in rows:
        v = evaluate_completion(view(**kw, checks=checks), CompletionPolicy())
        lines.append(
            f"| {title} | `{v.status}` | `{v.finish_reason}` | {v.reason} | "
            + ("是，继续运行" if v.nudge else "无，运行结束") + " |"
        )
    lines += [
        "",
        "判定顺序（自上而下，命中即止）：取消 → 致命错误 / 工具错误上限 → 预算用完 → 条件满足则成功 → "
        "关键操作被拒 → 必需检查失败（还有修复机会则继续，否则失败）→ 要求修改但无变更（还有提醒则继续，"
        "否则失败）→ 证据失效 / 缺失 / 范围未知则 unverified。",
        "",
        "“成功”只认证据：检查结果绑定它实际查看的文件版本（`files` 为 路径 → sha256）；没运行的检查不算通过；"
        "shell 命令可能改了任何文件，范围未知时不报成功；要求修改却没改，无论怎么结束都不是成功。",
    ]
    (OUT / "decision_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def scenarios(tmp: Path) -> None:
    def root(name: str) -> Path:
        p = tmp / name
        p.mkdir()
        (p / "calc.py").write_text(h.BROKEN, encoding="utf-8")
        return p

    spy_target = "aicoder.verification.runner.subprocess.run"

    def run_with_spy(coder, goal):
        with patch(spy_target, wraps=subprocess.run) as spy:
            result = h.run(coder, goal)
        return result, sum(1 for c in spy.call_args_list if "py_compile" in c.args[0])

    # W2-1 ------------------------------------------------------------------
    script = ["Fix.\n" + FIX_CALC, "Look.\n" + h.read("calc.py"), "Done."]
    r = root("w2-1-ok")
    coder = h.make_coder(r, script, confirm=[True])
    result, calls = run_with_spy(coder, "fix calc.py")
    save("W2-1", snapshot(coder, result, tmp, root=r, extra={"py_compile_calls": calls}))

    r = root("w2-1-no-evidence")
    coder = h.make_coder(r, script, confirm=[True], approval=h.NO_AUTO_CHECK)
    result, calls = run_with_spy(coder, "fix calc.py")
    save("W2-1-no-evidence", snapshot(coder, result, tmp, root=r, extra={"py_compile_calls": calls}))

    # W2-2 ------------------------------------------------------------------
    r = root("w2-2-says-done")
    coder = h.make_coder(r, ["已完成。", "已完成，无需修改。"])
    save("W2-2", snapshot(coder, h.run(coder, "给 add 函数加上参数校验"), tmp, root=r))

    r = root("w2-2-qa")
    coder = h.make_coder(r, ["It adds two numbers."], mode="plan")
    save("W2-2-qa", snapshot(coder, h.run(coder, "what does add do?"), tmp, root=r))

    # W2-3 ------------------------------------------------------------------
    def shell_rewrite(name: str, tool_source: str):
        r = tmp / name
        r.mkdir()
        h.init_git(r, {"calc.py": h.GOOD, "tool.py": tool_source})
        before = git_view(r)
        coder = h.make_coder(
            r,
            ["Fix.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"),
             "Cleanup.\n" + make_tool_call_xml("run_shell", command="python tool.py"),
             "Done.", "done."],
            confirm=[True, True], git=True, auto_commits=True,
        )
        result, calls = run_with_spy(coder, "fix calc.py")
        return save(name, snapshot(coder, result, tmp, root=r, git_before=before,
                                   extra={"py_compile_calls": calls}))

    shell_rewrite("W2-3-rewritten-broken", BREAKER)
    shell_rewrite("W2-3-rewritten-valid", "open('calc.py', 'w').write('def add(a, b):\\n    return 0\\n')\n")

    r = tmp / "W2-3-env-removed"
    r.mkdir()
    h.init_git(r, {"calc.py": h.GOOD})
    before = git_view(r)
    coder = h.make_coder(r, ["Fix.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."],
                         confirm=[True], git=True, auto_commits=True)
    with patch.object(sys, "executable", str(r / "gone" / "python.exe")):
        result = h.run(coder, "fix calc.py")
    save("W2-3-env-removed", snapshot(coder, result, tmp, root=r, git_before=before))

    # W2-4 ------------------------------------------------------------------
    r = root("w2-4-rejected")
    coder = h.make_coder(r, ["Writing.\n" + h.write("calc.py", "x = 1\n"), "Fine."], confirm=[False])
    save("W2-4-blocked", snapshot(coder, h.run(coder, "write calc.py"), tmp, root=r))

    r = tmp / "w2-4-budget"
    r.mkdir()
    for i in range(6):
        (r / f"f{i}.txt").write_text("x", encoding="utf-8")
    coder = h.make_coder(r, [f"Reading {i}.\n" + h.read(f"f{i}.txt") for i in range(6)])
    save("W2-4-budget", snapshot(coder, h.run(coder, "read everything"), tmp, root=r))

    class CancelOnApproval(FakeIO):
        def request_structured_approval(self, kind, desc, preview):
            self.cancel_requested = True
            return True

    r = root("w2-4-cancelled")
    coder = h.make_coder(r, ["Writing.\n" + h.write("calc.py", "x = 1\n"), "Done."], io=CancelOnApproval())
    save("W2-4-cancelled", snapshot(coder, h.run(coder, "write calc.py"), tmp, root=r))

    r = root("w2-4-llm-error")
    model = MagicMock()
    model.name = "bad-model"
    model.capabilities = SimpleNamespace(supports_tools=False, supports_streaming=True)
    model.max_input_tokens = 128000
    model.token_count = lambda messages: 0
    model.send_completion = MagicMock(side_effect=LLMError("bad-model", "API down"))
    coder = h.make_coder(r, [])
    coder.main_model = model
    save("W2-4-failed", snapshot(coder, h.run(coder, "anything"), tmp, root=r))

    # W2-5 ------------------------------------------------------------------
    r = root("w2-5-same-session")
    coder = h.make_coder(
        r,
        ["Writing.\n" + h.write("bad.py", "def x(:\n"), "Done.", "done.",
         "Writing.\n" + h.write("good.py", "def y():\n    pass\n"), "Done."],
        confirm=[True, True],
    )
    first = h.run(coder, "write bad.py")
    second = h.run(coder, "write good.py")
    save("W2-5-same-session", {
        "run_1": {"run_id": first.run_id, "status": first.status, "finish_reason": first.finish_reason,
                  "changed_files": first.changed_files, "unmet": first.unmet},
        "run_2": {"run_id": second.run_id, "status": second.status, "finish_reason": second.finish_reason,
                  "changed_files": second.changed_files, "checks": second.checks, "unmet": second.unmet,
                  "rejected": second.rejected},
        "terminal_events": [p["payload"]["status"] for p in h.finished(r)],
    })

    # W2-6 ------------------------------------------------------------------
    def commit_case(name: str, user_change: bool):
        r = tmp / name
        r.mkdir()
        h.init_git(r, {"calc.py": h.GOOD})
        if user_change:
            (r / "calc.py").write_text(h.GOOD.replace("a + b", "a + b  # my note"), encoding="utf-8")
        before = git_view(r)
        coder = h.make_coder(
            r,
            ["Document.\n" + h.edit("calc.py", "def add(a, b):", 'def add(a, b):\n    """Added."""'),
             "Done."],
            confirm=[True], git=True, auto_commits=True,
        )
        result = h.run(coder, "add a docstring")
        save(name, snapshot(coder, result, tmp, root=r, git_before=before))

    commit_case("W2-6-user-dirty", user_change=True)
    commit_case("W2-6-clean", user_change=False)

    registries = (len(_run_registry), len(_runner_registry))
    save("W2-5-registries", {"run_registry_size": registries[0], "runner_registry_size": registries[1]})


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="w2 evidence ")
    decision_table()
    scenarios(Path(tmp))
    leak = [p for p in (OUT / "cases").glob("*.json")
            if (USER.user and USER.user in p.read_text(encoding="utf-8"))
            or os.getcwd() in p.read_text(encoding="utf-8")]
    print("cases:", sorted(p.name for p in (OUT / "cases").glob("*.json")))
    print("leaks:", leak)


if __name__ == "__main__":
    main()
