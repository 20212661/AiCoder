# W3 证据索引

对应 [W3.md](../../W3.md) 的验收记录。所有文件已脱敏：工作区 `<repo>`，临时目录 `<tmp>`，解释器 `<python>`，用户目录 `<home>`，JDK `<jdk>`，Node 目录 `<node-dir>`，账户名 `<user>`。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W3 时的状态，以及改动前从代码读出的现状 |
| [environment.json](environment.json) | Python、Node、JDK、Maven、Wrapper、Spring Boot 的版本，HEAD 提交 |
| [w3_evidence.py](w3_evidence.py) | 证据生成脚本：用真实工具链把 W3-1～W3-5 重跑一遍并脱敏 |
| `cases/W3-1.json` | 本仓库根的 Python 检查与 aicoder-tui 的一次 typecheck，两个方向的结果 |
| `cases/W3-2.json` | 外部判定器对原始样例和参考解的结果，附各自自带测试的汇总 |
| `cases/W3-3-cot.json`、`cases/W3-3-function-calling.json` | 两条 Runner 的完整修复流程：结果、基线、两轮检查、模型收到的提醒、外部判定 |
| `cases/W3-3-*.round1.diff`、`.round2.diff` | 两轮的 diff，各在判定器给出结论的时刻从工作区取 |
| `cases/W3-4.json` | 三次错误答案到达上限；同一失败且工作区未变时提前停止 |
| `cases/W3-5.json` | 预置的无关失败被标为已有失败；Maven 不可用后 `unverified`，0 轮修复 |
| `judge/*.log` | Maven 完整输出：W3-2 的四次构建、W3-3 每条 Runner 的基线与两轮、最终工作区的外部判定、W3-5 的基线 |
| `judge/reference.patch` | 参考解相对原始样例的 diff |
| [w3_tests_output.txt](w3_tests_output.txt) | 两个新测试文件在 `AICODER_REAL_TOOLS=1` 下的输出：52 passed |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 全量回归：2026 passed、6 skipped |
| [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) | 改动前的全量回归：1983 passed |
| [ruff_gate.txt](ruff_gate.txt) / [tui_checks.txt](tui_checks.txt) | CI 语法门禁；TUI typecheck / test / build |

## 修复前后对照

“之前”一列来自改动前对代码的阅读（见 baseline.md），不是探针实测；“之后”一列是本目录里的实测结果。

| 现象 | W3 之前 | W3 之后 |
|---|---|---|
| 在仓库根改 `aicoder-tui/src/*.tsx` | 不触发任何检查，可以零证据 `succeeded` | 在 `aicoder-tui/` 跑一次 `tsc`；未授权时 `unverified / evidence_missing`（W3-1） |
| 同一轮改 Python、tsx、ts | 没有项目概念 | 根目录一次 `py_compile`，TUI 目录一次 `tsc`，结果各绑各的文件（W3-1） |
| 模型说“完成”时测试失败 | 提醒里只有输出前 400 字符，最多提醒一次 | 提醒含测试名、位置、消息、上次修改，最多两次修复（W3-3） |
| 只修了一个文件后重跑 | 没有重跑机制 | 结果绑定该项目全部改动文件，旧失败被替换（W3-3 第二轮） |
| 同一失败、工作区没变 | 没有早停 | 立即停止，不再重跑、不再提醒（W3-4） |
| 运行前就失败的测试 | 无法区分 | 标为已有失败，结局写明不是本次引入（W3-5） |
| Maven 不可用 | 无法识别 | `error / tool_missing`，`unverified`，0 轮修复（W3-5） |

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下，先 `npm --prefix aicoder-tui ci`，需要 JDK 17+：

~~~powershell
$env:AICODER_REAL_TOOLS = "1"
.venv\Scripts\python.exe docs\stages\evidence\W3\w3_evidence.py
.venv\Scripts\python.exe -m pytest -q aicoder\tests\test_project_verification.py aicoder\tests\test_repair_loop.py -p no:cacheprovider
~~~

不设 `AICODER_REAL_TOOLS` 时，这 6 个需要真实工具链的用例会 skip，其余照常运行。

单独跑外部判定器：

~~~powershell
.venv\Scripts\python.exe examples\order-service-acceptance\judge.py --sample examples\order-service
~~~

`w3_evidence.py` 会在 `aicoder/` 和 `aicoder-tui/src/` 下临时放三个探针文件，跑完即删；不要和测试套件同时运行。

## 核对时发现并修正的问题

- 证据第一版的脱敏顺序错了：先替换了 home，临时目录变成 `<home>\AppData\Local\Temp` 没有被整体替换。已改为长路径优先。
- 真实工具链的 W3-1 用例和证据脚本在重跑前把每个任务的 `files` 都换成了全部文件的新摘要，结果里的绑定看起来是错的（规划器本身是对的）。已改为按任务各自绑定，并补了断言。
- 第一遍全量回归有一次没有复现的失败，见 W3.md 的“本轮决定与遗留”。
