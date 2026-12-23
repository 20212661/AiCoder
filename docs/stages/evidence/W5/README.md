# W5 证据索引

对应 [W5.md](../../W5.md) 的验收记录。所有文件已脱敏：工作区 `<repo>`，临时目录 `<tmp>`，解释器 `<python>`，用户目录 `<home>`，系统 Python 目录 `<sys-python>`，账户名 `<user>`，主机名 `<host>`。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W5 时的状态，探针实测出的 13 条现状，以及改动前后的对照 |
| [baseline_probe.py](baseline_probe.py) | 现状探针：只替换模型，实测基线、三处中断、用户编辑、审批、操作身份、命令；同一脚本在改动前后各跑一次 |
| [baseline_probe_output.json](baseline_probe_output.json) / [baseline_probe_output_after.json](baseline_probe_output_after.json) | 探针在 **W5 之前** / **W5 之后**代码上的输出 |
| [environment.json](environment.json) | Python、langgraph、pytest、litellm、GitPython、Node、git 的版本，HEAD 提交 |
| [w5_evidence.py](w5_evidence.py) | 证据生成脚本：用和测试同一套夹具，对每个验收用例做真实的子进程硬退出再接续，逐条核对通过条件 |
| `aicoder/tests/w5_harness.py` | 故障注入夹具：在子进程里启动一轮脚本任务，由 `AICODER_FAULT` 指定的故障点硬退出（`os._exit(137)`，不做清理、不写终态事件） |
| [cases/W5-1.json](cases/W5-1.json) | 写入前终止：单次写入、一轮三个写入中断在第二个、Function Calling 路径 |
| [cases/W5-2.json](cases/W5-2.json) | 写入后、完成事件前终止：补记完成；磁盘内容既非原样也非目标内容时暂停；一轮三个；Function Calling |
| [cases/W5-3.json](cases/W5-3.json) | 完成事件已存、检查点未更新：检查点序号与结果序号、补齐的事件数、预算；还没有检查点时的单次写入 |
| [cases/W5-4.json](cases/W5-4.json) | 三个终止点各一次，用户编辑同一文件，另预置已暂存 / 未暂存 / 未跟踪三类变更；对照：没有用户编辑 |
| [cases/W5-5.json](cases/W5-5.json) | 待审批时退出后输入普通消息；重新问一次、回答决定结果；当前层级更宽时；结果未知的 Shell 命令（回答否 / 是）；带 LangGraph 检查点；同一会话两次相同的请求 |
| [cases/H13.json](cases/H13.json) | 三类未提交变更的摘要进了 `run_started`；Shell 写命令的前后差异；没有可见差异的命令仍报范围未知 |
| [cases/identity.json](cases/identity.json) | CoT 两轮的操作 ID；没有 ID 的事件不再被认领 |
| [cases/commands.json](cases/commands.json) | `/tasks`、`/task-diff`（用户随后改了文件再查一次）、`aicoder tasks` 的实际输出 |
| [timelines/](timelines/) | W5-1～W5-5 每个用例一份可读时间线：中断时的事件日志（seq、操作 ID、写前 / 将写入 / 写后摘要）、中断时的磁盘与 Git 状态、重启后打印的报告、恢复后新增的事件、恢复后的磁盘 |
| [w5_tests_output.txt](w5_tests_output.txt) | W5 的三个测试模块：`test_workspace_baseline.py`、`test_checkpoint_recovery.py`、`test_task_commands.py` |
| [test_workspace_baseline_before_fix.txt](test_workspace_baseline_before_fix.txt) / [test_checkpoint_recovery_before_fix.txt](test_checkpoint_recovery_before_fix.txt) / [test_task_commands_before_fix.txt](test_task_commands_before_fix.txt) | 三个模块在接线之前的输出（7 失败 / 31 失败 / 无法导入） |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 最终全量回归（含真实工具链用例）：2169 passed |
| [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) | 改动前的全量回归：2099 passed |
| [ruff_gate.txt](ruff_gate.txt) / [tui_checks.txt](tui_checks.txt) | CI 语法门禁；TUI typecheck / test / build |
| [sanitize_output.py](sanitize_output.py) | 把手工录下的原始输出去掉颜色码并脱敏：`python sanitize_output.py <raw> <out>` |

## 修复前后对照（同一探针）

两列都来自 [baseline_probe.py](baseline_probe.py) 的实测。“之前”是 W5 之前的代码，“之后”是本目录里的代码。

| 现象 | W5 之前 | W5 之后 |
|---|---|---|
| 运行开始时对已暂存、未暂存、未跟踪文件的记录 | 只有路径集合，不进事件 | `run_started` 带 `baseline`：三类各是“路径 → 摘要”，外加 HEAD；没有内容 |
| `touch made.txt` 之后 | 一条 `action: unknown`，账本里没有这个文件 | 一条 `created made.txt`（写前、写后摘要）；`touch` 属于“整件事就是改文件”的命令，不再留范围未知标记 |
| 只跑了 `cd sub`（没有可见差异）的运行 | 结果里 `unresolved_changes: 0`，判定器看不到 | 结果和 `run_finished` 里都是 1，未满足条件里列着“1 条 shell 命令可能修改了文件，变更范围未知” |
| 一次写入之后的事件种类 | 没有 `op_started`，没有 `run_checkpoint` | 多出 `op_started` 和两个 `run_checkpoint`（结果之后、验证之后），各自写明覆盖到哪个 seq |
| W5-1 写入前终止，普通消息 | 当新任务处理，没有任何提示 | 当新任务处理，并提示“Interrupted task still open … /resume-task …” |
| W5-1 写入前终止，`/resume-task` | 没有这个命令 | 报告“authorized, nothing was written — runs once now”；磁盘上 `def g(` 1 份，`succeeded` |
| W5-2 写入后终止，`/resume-task` | 没有 | 报告“verified by digest — recorded, not repeated”；日志里一条 `recovered` 结果、一条 `checkpoint_skip`，没有新的 `op_started`；1 份 |
| W5-3 结果已存、检查点未更新，`/resume-task` | 没有 | 报告 `completed steps (1)`；这次运行还没有检查点，整份日志重放；1 份，不重做。一轮三个写入的变体见 [cases/W5-3.json](cases/W5-3.json)：a.py 的结果在 seq 10，检查点事件在 seq 11（写明覆盖到 seq 10），b.py 的结果在 seq 14，“3 event(s) after it were applied” |
| W5-2 / W5-3 之后，不知情的模型重做同一动作 | `def g(` 2 份，运行报 `succeeded` | 仍然是 2 份——只有 `/resume-task` 会把已完成步骤告诉模型，普通消息不会 |
| W5-4 用户编辑同一文件，三类 Git 变更待处理 | 无冲突报告 | `/resume-task` 报告“log.py: changed since the run last saw it (recorded 5b76… now 4075…) — the current content is kept”；用户内容、暂存区、其他文件原样 |
| 结果未知的 Shell 命令 | 分不清“没执行”和“结果未知” | 日志有 `op_started`、没有结果；报告“outcome unknown — NOT re-run unless you say so”；不回答就不重跑，文件没有回来 |
| 阻塞式审批等待时退出，普通消息 | 不批准，也没有提示 | 不批准，提示 `/resume-task`；`/resume-task` 重新问一次，不回答就不写 |
| LangGraph 检查点模式下等待审批 | 运行以 `failed / no_result` 收场；重启后一句 “please continue” 放行了审批，写入执行，报 `succeeded` | 运行以 `blocked / key_operation_rejected` 收场（没人回答就是拒绝）；普通消息不创建文件 |
| CoT 两轮的工具调用 ID | 都是 `tc_0` | `tc_0_0`、`tc_1_0`（带轮次） |
| 事件没有 ID 时守卫的行为 | 按“工具名 + 参数哈希”认领，第二次同参请求会被当成已完成 | 不认领（`completed_count 0`） |
| `/tasks`、`/task-diff`、`/resume-task`、`aicoder tasks` | 都不存在 | 都有 |

两处说明：

- “之前”一列的输出由探针的早期版本产生。后来为了让“之后”一列能显示基线和检查点，探针给两个小节加了 `git=True`、换成有一次写入的运行，并补了显式 `/resume-task` 这一步。W5 之前的代码不读仓库状态、也没有这些命令，所以这些改动不影响“之前”一列的任何读数；“之前”的输出文件里没有 `then_resume_task` 这一项，原因就是当时没有这个命令。
- 带同一个 ID 的两轮调用仍然分不开（表里没列）：按 ID 去重的守卫天然如此，所以 CoT 的真实 ID 现在带轮次。

## 中断时间线

`timelines/W5-2.md` 是一份完整的例子。一次写入在日志里是四步：

```
seq 5   tool_call      edit_file tc_0_0   意图
seq 7   op_started     edit_file tc_0_0   开始：log.py 写前 2f02d7e80400，将写入 5003bd7c9453
seq 10  tool_result    edit_file tc_0_0   结果：modified log.py 2f02d7e80400→04974a019433
seq 18  run_checkpoint                    覆盖到 seq 17
```

三个故障点分别落在 `op_started` 之后、写入之前（W5-1），写入之后、`tool_result` 之前（W5-2），`tool_result` 之后、`run_checkpoint` 之前（W5-3）。接续时：W5-1 的操作在新的尝试里执行一次，带原来的操作 ID；W5-2 由守卫跳过，补一条 `recovered` 结果；W5-3 的结果补到检查点之上。每个用例的时间线文件里，中断时刻的表只包含进程结束前写下的事件。

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下，先 `npm --prefix aicoder-tui ci`：

~~~powershell
.venv\Scripts\python.exe docs\stages\evidence\W5\w5_evidence.py
.venv\Scripts\python.exe docs\stages\evidence\W5\baseline_probe.py docs\stages\evidence\W5\baseline_probe_output_after.json
.venv\Scripts\python.exe -m pytest -q aicoder\tests\test_workspace_baseline.py aicoder\tests\test_checkpoint_recovery.py aicoder\tests\test_task_commands.py -p no:cacheprovider
~~~

`w5_evidence.py` 内部的 `tests_output()` 会把这三个模块再跑一遍（约 10 分钟，每个用例都要起子进程），不要和别的测试同时运行。全量回归因此从 W4 结束时的 7 分钟变成 17 分钟。

## 核对时发现并修正的问题

- 恢复时未完成操作的执行顺序不对。意图事件记的是模型调用那一轮，开始事件记的是其后一轮，按“轮次 + 序号”排序会把只有意图的操作排到前面；现在只按意图在日志里的先后排，`test_second_of_three` 断言顺序。
- 接续的那一轮里，真正执行的操作没有写结果事件：执行节点把“写回当前步骤”和“写结果事件”绑在一起，而接续的一轮没有模型步骤。现在没有步骤时直接写事件存储。
- 证据脚本第一版把接续之后的事件也列进了“中断时的事件日志”；现在时间线只取进程结束前写下的事件。
- 测试夹具自己改正的几处：Windows 上 `core.autocrlf` 让磁盘文件和仓库 blob 的摘要不同；已跟踪文件改后再 `git add` 状态是 `M` 而不是 `A`；验证之后也会多一个检查点。
