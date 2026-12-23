# W6 证据索引

对应 [W6.md](../../W6.md) 的验收记录。所有文件已脱敏：工作区 `<repo>`，临时目录 `<tmp>`，解释器 `<python>`，用户目录 `<home>`，系统 Python 目录 `<sys-python>`，账户名 `<user>`，主机名 `<host>`。

这一阶段的两句话：

- **协议、离线回归做完了，也验过了。** `aicoder exec --json`、32 道题的判定器自测、两遍无密钥回归、并行隔离、从原始记录复算——都是真实进程的真实输出。
- **真实模型的 A/B 实验没有做。** 这台机器没有配置模型密钥，也没有批准预算。36 个槽位逐个标记为未运行，文档里没有任何提升的数字。演练用的是脚本模型，只说明评测的机器转得动。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W6 时的状态，探针实测出的 8 条现状，以及改动前后的对照 |
| [baseline_probe.py](baseline_probe.py) | 现状探针：只替换模型，实测命令行、题库、判定器、并行、无人应答的审批、报告字段、实验模块和 CI；同一个脚本在改动前后各跑一次 |
| [baseline_probe_output.json](baseline_probe_output.json) / [baseline_probe_output_after.json](baseline_probe_output_after.json) | 探针在 **W6 之前** / **W6 之后**代码上的输出 |
| [environment.json](environment.json) | Python、langgraph、pytest、litellm、GitPython 的版本，HEAD 提交，是否配置了模型密钥 |
| [w6_evidence.py](w6_evidence.py) | 证据生成脚本：对每个验收用例做真实的子进程运行，逐条核对通过条件 |
| [cases/W6-1.json](cases/W6-1.json) | `aicoder exec --json` 的七种情形：成功、失败、需要审批、未验证、预算用完、写入后被终止、接续。退出码、标准输出的行数和种类、终态条数、标准错误 |
| [protocol/](protocol/) | 七种情形的标准输出原文（`.jsonl`）和标准错误原文（`.stderr.txt`） |
| [cases/W6-2.json](cases/W6-2.json) | 判定器自测（32 题、46 个坏样本）、两遍无密钥回归、CI 的评测步骤、脚本进程不加载模型供应商模块 |
| [selftest.txt](selftest.txt) / [selftest.json](selftest.json) | `aicoder benchmark --selftest` 的输出和结构化结果 |
| [scripted_reference.txt](scripted_reference.txt) / [.json](scripted_reference.json) | 32 题参考解的无密钥回归（脚本模型） |
| [scripted_claim.txt](scripted_claim.txt) / [.json](scripted_claim.json) | 32 题“自称完成”的无密钥回归（脚本模型） |
| [cases/W6-3.json](cases/W6-3.json) | 两道文件名完全相同的题同时运行：各自的文件摘要、日志里开过的运行、会话、用量；评测进程的工作目录；主仓库的前后状态 |
| [cases/W6-4.json](cases/W6-4.json) | A/B 实验：36 个槽位的计划，真实模型实验的逐槽标记，演练的逐槽结果与失败分类，超时留在记录里的演练 |
| [cases/W6-5.json](cases/W6-5.json) | 用独立的计数代码从原始记录重算每一项指标，与汇总逐项核对 |
| [cases/tasks.json](cases/tasks.json) | 32 道题的清单：类别、必需检查、参考解涉及的文件、坏样本数、参考脚本轮数 |
| [ab/ab_config.json](ab/ab_config.json) | 对照实验的配置：6 道题、两组的预算、重复次数、种子、费用上限 |
| [ab/plan.json](ab/plan.json) / [ab/records.jsonl](ab/records.jsonl) / [ab/summary.json](ab/summary.json) | 真实模型实验：计划、逐槽记录（36 条，全部是未运行及原因）、汇总（不完整，不下结论） |
| [ab/dryrun-scripted/](ab/dryrun-scripted/) | 同一份计划用脚本模型走的演练：计划、试跑、逐槽记录（36 条）、汇总，以及第一轮 12 个槽位的会话日志（`logs/`） |
| [ab/dryrun-timeout-kept/](ab/dryrun-timeout-kept/) | 把单进程时限设成 0.5 秒的演练：超时的槽位留在记录里 |
| [w6_tests_output.txt](w6_tests_output.txt) | W6 的三个测试模块：`test_exec.py`、`test_benchmark.py`、`test_experiment.py` |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 最终全量回归（含真实工具链用例） |
| [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) | 改动前的全量回归：2169 passed（W5 结束时的那一次） |
| [ruff_gate.txt](ruff_gate.txt) / [tui_checks.txt](tui_checks.txt) | CI 语法门禁；TUI typecheck / test / build（TUI 代码没有改动） |
| [sanitize_output.py](sanitize_output.py) | 把手工录下的原始输出去掉颜色码并脱敏：`python sanitize_output.py <raw> <out>` |

## 修复前后对照（同一探针）

两列都来自 [baseline_probe.py](baseline_probe.py) 的实测。“之前”是 W6 之前的代码，“之后”是本目录里的代码。

| 现象 | W6 之前 | W6 之后 |
|---|---|---|
| `aicoder exec --json` 接一个能完成的任务 | `invalid choice: 'exec'`，退出码 2，标准输出为空 | 退出码 0，标准输出 22 行，最后一行是 `run_finished`，`succeeded / checks_passed` |
| 接一个只说“修好了”的任务 | 同上 | 退出码 1，`failed / requirement_unmet`，文件没动 |
| 接一个需要审批的任务（没有给权限） | 同上 | 退出码 3，`blocked / approval_unavailable`，文件没动 |
| 接一个写入后被强制终止的任务 | 同上 | 退出码 137，标准输出 8 行、没有终态，文件已写入而无人记录 |
| 没有人可以回答审批的运行 | `blocked / key_operation_rejected`，“用户拒绝了关键操作”，`by: user` | `blocked / approval_unavailable`，“需要授权才能继续，但这次运行没有人可以回答”，`by: unattended` |
| 题库 | 20 题；题面带参考解、坏样本、必需检查、类别的各是 0 道 | 32 题；32 道都带参考解，46 个坏样本，修复类和子项目类声明 `test_subset` |
| 判定器自测 | 没有这个命令 | `aicoder benchmark --selftest`：32 题全部通过 |
| 两道文件名相同的题同时运行 | 两次运行落在同一个目录；那份日志里混着两次运行的 43 个事件；另一个任务用量记成 0，被共用的任务用量是两次之和；两次都自报 `succeeded`，判定器都不过 | 各自的目录、各自的日志（各开过 1 次运行）、用量各是 2 次模型调用 1 次工具调用；都通过；评测进程的工作目录不变；运行器不再调用 `os.chdir` |
| 评测报告的字段 | 8 个 | 原有 8 个不变，另有模型种类、是否算模型结果、四项指标、按类别汇总；每条结果带状态、原因码、失败分类、用量、日志归属 |
| 没有密钥时的评测 | 运行器逐题返回错误；CI 里没有评测步骤 | 自测和两遍回归都不需要密钥；CI 的 backend 任务有三步 |
| 对照实验 | 没有实验模块 | 计划、试跑估费、费用上限、逐槽记录、失败分类、每题日志、汇总、复算 |

## 协议样例

[protocol/success.jsonl](protocol/success.jsonl) 是一次成功任务的标准输出原文。每一行是一个事件，字段固定：

```
{"schema_version": 1, "task_id": "task-…", "run_id": "run-…", "seq": 1, "kind": "run_started", "payload": {…}}
…
{"schema_version": 1, "task_id": "task-…", "run_id": "run-…", "seq": 22, "kind": "run_finished", "payload": {"status": "succeeded", …}}
```

[protocol/interrupted.jsonl](protocol/interrupted.jsonl) 是写入之后被强制终止的那一次：8 行，最后一行是 `op_started`，没有 `run_finished`。约定、退出码表和读取方式见 [exec-protocol.md](../../../exec-protocol.md)。

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下（都不需要密钥）：

~~~powershell
.venv\Scripts\python.exe docs\stages\evidence\W6\w6_evidence.py
.venv\Scripts\python.exe docs\stages\evidence\W6\baseline_probe.py docs\stages\evidence\W6\baseline_probe_output_after.json
.venv\Scripts\python.exe -m pytest -q aicoder\tests\test_exec.py aicoder\tests\test_benchmark.py aicoder\tests\test_experiment.py -p no:cacheprovider
~~~

`w6_evidence.py` 会重跑两遍 32 题的回归和一次 36 槽位的演练，约 13 分钟；目录里已有的演练记录会被沿用，删掉 `ab/dryrun-scripted/records.jsonl` 才会全部重跑。不要和别的测试同时运行。

要跑真实模型的 A/B 实验：在 [ab/ab_config.json](ab/ab_config.json) 里填 `model` 和 `max_total_usd`，然后 `aicoder benchmark --ab docs/stages/evidence/W6/ab/ab_config.json --ab-out <仓库外的目录>`。

## 核对时发现并修正的问题

- **信封里的 `task_id` 不该取检查项的名字。** `verification_result` 的载荷里也有一个 `task_id`（`syntax_check`、`lint`），第一版把它当成了任务的 `task_id`，一条流里出现三个不同的“任务号”。现在只有 `run_started` / `run_finished` 载荷里的才是任务号。
- **接续任务的流里混进了上一次尝试的收尾记录。** 运行时会先给被中断的那次补一条终态，它排在 `run_started` 之前。现在流从 `run_started` 开始，那条记录留在会话日志里。
- **输出流的包装层会关掉底层流。** 为了不受控制台编码影响，第一版在标准输出上套了一层 UTF-8 包装；它被回收时把 pytest 自己的流一起关了。现在直接往字节缓冲写，不包装。
- **`max_tool_calls=0` 实际上是 2000。** 预算里 0 被当成“未配置”。现在 0 就是 0。
- **我自己引入又自己修掉的一处：** 为了禁止脚本运行调用模型，守卫先 `import litellm` 再替换它——于是每次脚本运行都为了禁用它而加载四千多个模块，启动要 10 秒以上。改成导入钩子之后，一次脚本运行约 4.5 秒。顺带把 Function Calling 运行器顶部的 `import litellm` 改成了第一次请求时才导入。
- **两处出题的疏漏，都是测试抓到的：** 一道子项目题的 `required_checks` 被我的一次编辑接到了注释行里；一道修复题的测试文件没按“同名测试”的约定命名，声明的 `test_subset` 没有可跑的测试，运行时如实报了 `evidence_missing`。
- **证据脚本自己的四处问题，都是“逐条核对通过条件”抓到的**（和 W5 一样）：一条通过条件把“只有成功退出码为 0”写成了“只有 success 这一个场景退出码为 0”，而接续的场景本来也是成功；一个场景少记了一个字段；一条通过条件拿列表顺序当条件。还有一处出在复算本身——独立复算第一版对偶数条记录取的中位数是偏上的那个数，汇总用的是标准中位数（中间两个数取平均），四处耗时中位数因此对不上。**汇总的数字是对的，错的是复算的代码**；改对之后 136 条记录的每一项都一致。这也说明了为什么复算要单独写一遍：它第一次运行报出的不一致，正是它自己需要被核对的地方。
