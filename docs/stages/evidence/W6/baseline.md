# W6 基线

- 记录日期：2026-12-18
- 提交：`0817b128a8c03dbf049466ee78557c035c12a256`（分支 main）加未提交改动（进入 W1 前的改动、W1～W5 的改动）
- 环境：Windows 11 10.0.26300 · Python 3.12.10（`.venv`）· pytest 9.2.0 · langgraph 1.3.3 · litellm 1.113.5 · GitPython 3.2.1 · Node v26.12.1 · git 2.56.1
- 进入条件：W2 的结果协议稳定（`RunResult`，见 [W2 证据](../W2/README.md)）；W3、W5 的样例可运行；W5 的故障点（见 [W5 证据](../W5/README.md)）。**真实实验另需可用的模型、费用上限和固定配置——本机没有配置任何模型密钥**（环境变量里没有 `*_API_KEY`，`~/.aicoder/settings.json` 不存在），见 [environment.json](environment.json)
- 起点回归：改动前全量（含真实工具链用例，`AICODER_REAL_TOOLS=1`）**2169 passed、0 skipped**（[baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt)，即 W5 结束时的那次；W5 最终回归之后工作区只动过文档）

## 探针

[baseline_probe.py](baseline_probe.py) 在改动前的代码上运行，输出 [baseline_probe_output.json](baseline_probe_output.json)。只替换模型；命令行、运行时、工具、文件系统、图、验证器、事件存储和评测运行器都是真实实现。探针只记录观察到的读数，不断言对错，所以同一个脚本在 W6 完成后再跑一遍就得到“之后”一列（`baseline_probe_output_after.json`）。

## W6 之前的现状

以下都是探针实测，不是读代码的推断。

**执行入口（H16）**

1. **没有 `exec` 子命令。** `aicoder` 只有 `config`、`trace`、`tasks`、`benchmark` 四个子命令。`aicoder exec --json …` 不论接的是成功、失败、需要审批还是中断的任务，都是参数解析器的 `invalid choice: 'exec'`：退出码 2，标准输出一个字都没有。现有的非交互方式只有 `--message`，它不给调用方结构化的结果，退出码也总是 0。
2. **没人应答审批时，运行报的是“用户拒绝”。** 一个 IO 永远不回答的运行以 `blocked` 收场，这没错；但原因写成“用户拒绝了关键操作：write_file（User rejected the tool call.）”，`rejected[].by` 记的是 `user`。并没有用户拒绝，只是没有人可以回答。

**题库与运行器（H17）**

3. **题面不带答案。** 20 道题，注册表里每道题只有题干、夹具和判定器；参考解、坏样本、必需检查、类别这些字段一个都没有（0 / 20）。参考解散落在测试文件各自写的 solve 函数里，评测运行器用不上。
4. **判定器没有一次核对全部题目的办法。** 只能靠测试文件里逐题写的用例；没有命令、没有汇总。
5. **两道题同时跑会串。** 旧运行器在父进程里 `os.chdir()` 到题目目录再运行，两道题的文件名完全相同（`calc.py`、`common.py`）。探针让两次运行都切完目录再继续——这是真实调度里合法的一种交错：
   - 后切目录的任务“赢”：两次运行都落在它的目录里，另一个任务的模型被调用时，进程的当前目录是对方的；
   - 那个目录里唯一的日志 `default.jsonl` 混着两次运行的 **43 个事件**；另一个任务自己的目录里没有日志，用量记成 0 次模型调用、0 次工具调用；
   - 日志被共用的那个任务，用量是两次运行之和：3 次模型调用、2 次工具调用，而它自己的脚本只有 2 次和 1 次；
   - 两次运行都自报 `succeeded / checks_passed`，外部判定器两个都不通过。

   谁后切目录是随机的，所以受害的是哪个任务每次不同，串用本身每次都发生。
6. **报告只有八个字段。** `tasks`、`success`、`success_rate`、五个 `avg_*`。没有模型种类，没有误报完成率、修复成功率，没有环境异常，单条结果里也没有运行是怎么结束的。
7. **没有密钥就没有评测。** 运行器第一件事是查密钥，没有就逐题返回错误；没有脚本模型，CI 工作流里也没有任何评测步骤。

**对照实验（H18）**

8. **没有实验的任何零件。** `aicoder.benchmark` 里没有实验计划、槽位、记录、估费、复算的代码。

## 之后

W6 完成后用同一个探针再跑一遍，输出 [baseline_probe_output_after.json](baseline_probe_output_after.json)。逐条对照见 [README.md](README.md) 的“修复前后对照”。上面 8 条：

- **第 1 条：有了 `exec`。** 子命令是 `benchmark`、`config`、`exec`、`tasks`、`trace`。同一个任务，成功退出码 0（22 行，最后一行 `run_finished`，`succeeded / checks_passed`）；只说“修好了”而不改动是 1；需要审批而没给权限是 3（`blocked / approval_unavailable`）；写入后被强制终止是 137（8 行，没有终态）。每一条流都是六个固定字段、逐行可解析。
- **第 2 条：原因说的是实情。** 还是 `blocked`，但原因是 `approval_unavailable`——“需要授权才能继续，但这次运行没有人可以回答”，`rejected[].by` 是 `unattended`，文件没有被创建。
- **第 3 条：题面自带答案。** 32 道题；参考解、坏样本、必需检查、类别这七类字段 32 道题都有。
- **第 4 条：一条命令核对全部题。** 探针直接跑自测：32 题的初始状态被拒、参考解被接受，46 个坏样本被拒。
- **第 5 条：不串了。** 同样的两道题、同样的交错方式：运行器一次也没有调用 `os.chdir`（探针的包装函数没被触发），评测进程的工作目录前后不变；两道题各在自己的目录里（`calc.py` 分别是 `MARK = 'add'` 和 `MARK = 'sub'`），各自的日志只开过一次运行、只含自己的目标，用量各是 2 次模型调用、1 次工具调用，外部判定器两道都通过。
- **第 6 条：报告说出运行的结局。** 原有 8 个字段不变，另有 `model_kind`、`counts_as_model_result`、`reported_successes`、`summary`、`by_category`、`variant`；单条结果带 `status`、`finish_reason`、`failure_class`、用量、退出码、`run_id`、会话、日志里的事件数和外来运行数。
- **第 7 条：没有密钥也能评测。** CI 的 backend 任务多了一个步骤、三条命令（判定器自测、参考解必须全过、自称完成必须全不过），工作流里没有 `secrets`。
- **第 8 条：实验的零件都在。** `aicoder.benchmark.experiment`（`plan_slots`、`run_experiment`、`recompute`、`config_hash` 等）和 `aicoder.benchmark.metrics`（`summarize`、`compare`、`render_summary`）。
- **没有变的那一条：本机仍然没有模型密钥。** 所以真实模型的评测和 H18 的 A/B 实验仍然跑不了，这是如实的状态。

探针为“之后”一列做过一处修订：并行小节交给运行器的目录不再预先铺好夹具，因为 W6 的运行器会自己铺夹具、要求目录为空。W5 的运行器自己另建临时目录、从不看这几个目录，它那一列的读数（`metrics_reads`、`logs_when_the_last_run_read_them`、`process_dir_while_its_model_ran`、`result`）都来自它自己建的目录，所以“之前”一列不受影响；“之前”输出里并行小节的 `given_dir_*` 几项描述的是那几个没被用到的目录，没有意义。
