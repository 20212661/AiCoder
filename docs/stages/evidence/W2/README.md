# W2 证据索引

对应 [W2.md](../../W2.md) 的验收记录。所有文件已脱敏：工作区 `<repo>`，临时目录 `<tmp>`，解释器 `<python>`，用户目录 `<home>`，账户名 `<user>`。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W2 时的状态与现状探针结论 |
| [baseline_probe.py](baseline_probe.py) / [baseline_probe_output.json](baseline_probe_output.json) | 现状探针及其在 **W2 之前**代码上的输出 |
| [baseline_probe_output_after.json](baseline_probe_output_after.json) | 同一探针在 W2 之后的输出（对照用） |
| [decision_table.md](decision_table.md) | 状态决策表：13 个场景的 status、finish_reason、说明 |
| `cases/*.json` | 每个验收用例的终态 JSON 样例：status、变更文件、检查证据、未满足项、用量、CLI 状态行；涉及提交的附 Git 前后 log / status / diff |
| [w2_tests_output.txt](w2_tests_output.txt) | `test_completion.py` + `test_run_result.py`：107 passed |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 全量测试：1983 passed |
| [ruff_gate.txt](ruff_gate.txt) / [tui_checks.txt](tui_checks.txt) | CI 语法门禁；TUI typecheck / test / build |

## 修复前后对照（同一探针）

| 现象 | W2 之前 | W2 之后 |
|---|---|---|
| 成功、检查失败、无检查三个样本 | 都是 `phase: done`，文本相同，无法区分 | 各有一条 `run_finished`，status 分别为 succeeded / failed / unverified |
| 模型只回 "Done."，没有任何修改 | 与成功无法区分 | 得到一次提醒，仍无修改则 `failed / requirement_unmet` |
| LLM 报错 | 返回 None，事件为空 | `failed / llm_error`，有且只有一条终态事件 |
| 同一会话第二轮的台账 | `[a.py, b.py]`，带上第一轮的文件 | `[b.py]`，每轮从空台账开始 |
| 两个无 id 会话的注册键 | 都是 `"default"` | 各自的 `run-…` |
| 循环预算耗尽且最后一次检查失败 | 自动提交了坏代码（`48cab3a (no commit message provided)`） | `budget_exhausted`，不提交 |

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下：

~~~powershell
.venv\Scripts\python.exe docs\stages\evidence\W2\w2_evidence.py     # 决策表 + cases/
.venv\Scripts\python.exe -m pytest -q aicoder\tests\test_completion.py aicoder\tests\test_run_result.py -p no:cacheprovider
~~~

`baseline_probe.py` 仍然可以运行，但它记录的是“现状”，只有在 W2 之前的代码上才会输出 `baseline_probe_output.json` 那样的结果。
