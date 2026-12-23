# W4 证据索引

对应 [W4.md](../../W4.md) 的验收记录。所有文件已脱敏：工作区 `<repo>`，临时目录 `<tmp>`，解释器 `<python>`，用户目录 `<home>`，系统 Python 目录 `<sys-python>`，账户名 `<user>`，主机名 `<host>`。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W4 时的状态，以及改动前探针实测出的 20 条现状 |
| [baseline_probe.py](baseline_probe.py) | 现状探针：只替换模型，实测预算、用量、停滞、上下文、RPC、TUI 的行为；同一脚本在改动前后各跑一次 |
| [baseline_probe_output.json](baseline_probe_output.json) / [baseline_probe_output_after.json](baseline_probe_output_after.json) | 探针在 **W4 之前** / **W4 之后**代码上的输出 |
| [environment.json](environment.json) | Python、langgraph、pytest、litellm、Node、TypeScript 的版本，HEAD 提交 |
| [w4_evidence.py](w4_evidence.py) | 证据生成脚本：用真实运行时把 W4-1～W4-5 重跑一遍、生成 TUI fixture、演示与时序图 |
| [sanitize_output.py](sanitize_output.py) | 把手工录下的原始输出（pytest、npm、ruff）去掉颜色码并脱敏：`python sanitize_output.py <raw> <out>` |
| [cases/W4-1.json](cases/W4-1.json) | 模型上限 2、工具上限 1、时间耗尽（假时钟）、提醒不能越过上限、默认预算下完整的两次修复、40 次预算穿过图 |
| [cases/W4-2.json](cases/W4-2.json) | 同一搜索重复六遍：第 2 次提醒、第 3 次停止；停止点随设置变；文件版本变化时计数重置；每轮都改文件时不误判 |
| [cases/W4-3.json](cases/W4-3.json) | 两条 Runner 各读四个 28 KB 文件：每次请求的 token 数、目标是否在、结果数、配对、摘要调用次数；一次压缩的前后对照 |
| [samples/W4-3-before.txt](samples/W4-3-before.txt) / [samples/W4-3-after.txt](samples/W4-3-after.txt) | 压缩前后同一次请求里每条消息的角色、长度和开头 |
| [cases/W4-4.json](cases/W4-4.json) | 成功、失败、预算耗尽三个脚本各自在 CLI、RPC、事件日志、TUI 四处的结果，逐项是否一致；事件重放与迟到事件 |
| [cases/W4-5.json](cases/W4-5.json) | 三种结局在三处的显示；请求全部失败时的未知用量；没有用量字段的记录；RPC 上拒绝审批 |
| `aicoder-tui/tests/fixtures/w4-run-*.jsonl` | 后端为五个脚本实际发出的通知，每行一条（成功、失败、预算耗尽、用量未知、审批被拒）；TUI 测试回放它们 |
| [demo/w4-demo.cast](demo/w4-demo.cast) / [demo/w4-demo.md](demo/w4-demo.md) | 90 秒演示：asciinema 文件和逐帧文稿 |
| [demo/sequence-diagram.md](demo/sequence-diagram.md) | 时序图：脚本②从提交到终态，按后端实际发出的通知顺序生成 |
| [w4_tests_output.txt](w4_tests_output.txt) | W4 的测试模块：`test_run_budget.py`、`test_rpc_e2e.py`、`test_context_packer.py`、`test_completion.py` |
| [h10_tests_before_fix.txt](h10_tests_before_fix.txt) / [h11_tests_before_fix.txt](h11_tests_before_fix.txt) | H10、H11 的测试在实现之前的输出 |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 全量回归（含真实工具链用例） |
| [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) | 改动前的全量回归：2026 passed、6 skipped |
| [ruff_gate.txt](ruff_gate.txt) / [tui_checks.txt](tui_checks.txt) | CI 语法门禁；TUI typecheck / test / build |

## 修复前后对照（同一探针）

两列都来自 [baseline_probe.py](baseline_probe.py) 的实测，“之前”是 W4 之前的代码，“之后”是本目录里的代码。

| 现象 | W4 之前 | W4 之后 |
|---|---|---|
| 把模型上限设为 2 | 做不到：上限是常量 5 | 脚本要 4 次调用，实际 2 次；`budget_exhausted / loops_exhausted`，终态一次（W4-1） |
| 模型第 5 次说“完成”却没改文件 | 判定器的提醒换来第 6 次调用（6/5） | 上限 5 时恰好 5 次（`test_run_budget.py`）；探针用默认上限，该脚本在预算内结束 |
| 工具上限 1 | 没有工具上限 | 执行 1 次，其余不执行但各有结果；`tool_calls_exhausted`（W4-1） |
| 时间耗尽 | 没有时间上限 | 假时钟 12/10 秒，`time_exhausted`，第 3 次调用没有发出（W4-1） |
| 3 次请求全部失败 | 用量是 0 次调用、0 token | 1 次调用、3 次请求、token 未知 |
| 第一次失败第二次成功 | 与一次成功无法区分 | `attempts: 2`，失败的那次记为未知 |
| 不带用量记录的结果 | 看起来是真实的 0 | `token_quality: unknown`，token 为 `null` |
| 同一批事件喂两遍 | 调用、token、费用都翻倍 | 只计一次 |
| CLI 运行结束 | 只有 `[run] …` 一行 | 多一行 `usage: 2 model calls, 1 tool call, ~165 in / ~29 out (estimated)` |
| 同一个搜索做 6 遍 | 没有提示，跑到 5 轮上限 | 第 2 遍提醒模型，第 3 遍停止：`budget_exhausted / stalled`（W4-2） |
| 读一个 30 KB 文件之后的请求 | 22 个 token，目标没了，结果没了 | 7517 token，在窗口内；目标在，最新结果保留约九成并带截断标记，旧的一轮整轮让位；摘要模型调用 0 次。W4-3 用 28 KB 的文件，四个结果都留了下来 |
| 上述过程的摘要调用 | 5 次，不计入用量也不占预算 | 0 次：压缩是确定性的，不调模型 |
| FC 历史裁到 350 token | 开头是两条没有调用的 `tool` 消息 | 请求、调用、结果作为一个整体一起丢，保留的部分以请求开头 |
| 打包时的工具日志 | 预算 8000，实际发出 10044 | 超出部分被截短，`trims` 记录原因 |
| 裁剪原因 | 不记录 | `trims`（打包层）和 `compaction_applied` 事件（窗口层），逐项记原因与前后大小 |
| 成功 / 失败 / 预算耗尽三次运行的通知流 | 方法集合相同，无法区分 | 各有一条 `run/finished`，状态各自不同（W4-4） |
| 事件 | 没有序号，通知没有 run_id | 每个事件带 `seq`，每条运行通知带 `run_id` + `seq` |
| TUI | 没有 runStore，空闲时只显示 `ready` | `runStore` + 运行面板；空闲时显示上一次运行的结局 |
| `read_file` 不传 `end_line` 读 300 行文件 | 返回 1 行 | 返回 300 行 |

探针里“孤立工具结果”的判定比较粗：它把同一次调用的第二个结果也算作“没有对应调用”（FC 允许一次调用带多个结果），所以摘要替换那一行“之后”仍是 1。精确的判定在测试里，`test_context_packer.py` 的 `pairing()`，两处都是 0。

探针的“预算耗尽”一节在改动后显示 `failed`：它用的是默认上限，而默认上限从 5 变成了 12，六次读取之后模型自己说了“完成”。需要预算耗尽的脚本要显式设上限，`cases/W4-4.json` 里的“budget”脚本就是这么做的。

## 三个脚本、四处结果（W4-4）

同一个脚本各跑两次（CLI 一次、RPC 一次），RPC 那次的通知再经 TUI 真实的 `runStore` 回放：

| 脚本 | 事件日志 | CLI | RPC | TUI 面板首行 |
|---|---|---|---|---|
| 修改后检查通过 | `succeeded` | `[run] succeeded — 1 file(s) changed` | `succeeded / checks_passed` | `■ succeeded (checks_passed)` |
| 写入坏文件，提醒后原样重交 | `failed` | `[run] failed — 1 file(s) changed` | `failed / checks_failed` | `■ failed (checks_failed)` |
| 模型上限 2，第三次仍要调用 | `budget_exhausted` | `[run] budget_exhausted` | `budget_exhausted / loops_exhausted` | `■ budget_exhausted (loops_exhausted)` |

每个脚本的状态、改动文件数、用量、停止的预算维度四处一致，事件日志里各只有一条终态；见 [cases/W4-4.json](cases/W4-4.json) 的 `agree`。

重放与迟到事件：同一份事件日志（19 个事件）喂两遍，第一遍转发 15 条通知，重放那遍还是 15 条，计数不变；一条迟到的 `run/progress` 带着 `run-…` 和 `seq 17`，而当前运行的第一条是另一个 `run_id`、`seq 1`——TUI 靠 `(run_id, seq)` 把前者丢弃。TUI 一侧的检查在 `aicoder-tui/tests/runFixtures.test.ts`：每个 fixture 的每条通知发两遍、中间夹进上一个运行的迟到事件，结局与干净回放完全相同。

## 关于 90 秒演示

`demo/w4-demo.cast` 可以用 `asciinema play demo/w4-demo.cast` 回放。要说清楚它是什么：

- 三个脚本确实跑了真实运行时（工具、文件系统、图、验证器、事件存储、RPC），只替换模型。
- 面板里的每一行由 TUI 的真实 `runStore` / `runView` 算出（`aicoder-tui/scripts/replay-run.ts` 回放后端实际发出的通知），不是手写的。
- 外框、标题和每帧的间隔是示意。三个脚本真实跑完各约 1 秒；为了能看清，帧间隔被拉长到总计 90 秒。
- 这不是录屏。真正的终端录屏需要你在 TTY 里启动 TUI 录制，这一步留给你。

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下，先 `npm --prefix aicoder-tui ci`：

~~~powershell
.venv\Scripts\python.exe docs\stages\evidence\W4\w4_evidence.py
.venv\Scripts\python.exe docs\stages\evidence\W4\baseline_probe.py docs\stages\evidence\W4\baseline_probe_output_after.json
.venv\Scripts\python.exe -m pytest -q aicoder\tests\test_run_budget.py aicoder\tests\test_rpc_e2e.py aicoder\tests\test_context_packer.py -p no:cacheprovider
npm --prefix aicoder-tui test
~~~

`w4_evidence.py` 会覆盖 `aicoder-tui/tests/fixtures/w4-run-*.jsonl`：每次生成的 `run_id` 和时间戳不同，TUI 测试不依赖具体值。它内部的 `tests_output()` 会再跑一遍 pytest，不要和别的测试同时运行。

## 核对时发现并修正的问题

- 证据第一版的 CLI 一栏把“成功”脚本记成了 `failed`：采集 CLI 输出的 `TranscriptIO` 没有实现文件读写，`edit_file` 读不到文件。修的是采集器，运行时没有问题。
- 一致性比较起初把兼容字段 `estimated` 也算进去，报 `usage: false`；现在只比读者看得到的数值字段。
- 窗口装不下单个最新结果时，兜底逻辑先把它截到预算的三分之一；现在只截到刚好装下，其余空间都留给它。
- TUI 面板有 “2 retrieds” 的语法错误和 “thinking — thinking” 的重复文案，已改。
