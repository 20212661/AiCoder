# W7 证据索引

对应 [W7.md](../../W7.md) 的验收记录。所有文件已脱敏：工作区 `<repo>`，临时目录 `<tmp>`，解释器 `<python>`，用户目录 `<home>`，系统 Python 目录 `<sys-python>`，账户名 `<user>`，主机名 `<host>`，JDK `<jdk>`，Maven `<maven>`。

这一阶段的三句话：

- **服务做完了，五个用例是对真实的服务验的。** 一个 `java -jar` 进程、真实的 `aicoder exec --json` 子进程、样例的隔离副本；26 条通过条件逐条核对，全部满足。
- **“先请求正常停止”靠给 `aicoder exec` 新加的 `--stop-file`。** Java 没有可移植的办法给子进程发信号。Worker 在下一个安全点自己以 `cancelled` 结束，有终态、退出码 6；超时才结束进程树。
- **Worker 全部是脚本模型。** 本机没有模型密钥，也没有任何真实模型的运行。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W7 时的状态，探针实测出的 7 条现状，以及改动前后的对照 |
| [baseline_probe.py](baseline_probe.py) | 现状探针：只替换模型，实测 Worker 的命令、信封和退出码、停止的办法、服务目录、CI、文档和样例；同一个脚本在改动前后各跑一次 |
| [baseline_probe_output.json](baseline_probe_output.json) / [baseline_probe_output_after.json](baseline_probe_output_after.json) | 探针在 **W7 之前** / **W7 之后**代码上的输出 |
| [environment.json](environment.json) | Python、Java、Maven 的版本，Spring Boot 与 H2 的版本，HEAD 提交，jar 的大小，是否配置了模型密钥 |
| [samples.py](samples.py) | 两个隔离样例的十六份副本和登记列表：每个任务一份，登记列表只指向副本 |
| [workspaces.json](workspaces.json) | 证据运行时实际用的登记列表 |
| [w7_evidence.py](w7_evidence.py) | 证据生成脚本：打包、起真实的服务进程、用 HTTP 驱动五个用例、逐条核对通过条件、跑 Java 测试套件 |
| [cases/W7-1.json](cases/W7-1.json) | 十个同键请求同时到达，再用同键提交不同内容 |
| [cases/W7-2.json](cases/W7-2.json) | 两个样例同时运行；队列满了；四个未登记的路径 |
| [cases/W7-3.json](cases/W7-3.json) | 第 3 条之后断线、凭序号重连：两次连接各收到什么，去重后的序列与数据库序列的对照 |
| [cases/W7-4.json](cases/W7-4.json) | 取消排队中的、停在暂停里的、停在长命令里的任务；停止文件出现和消失的时刻；迟到成功事件所在的 Java 测试 |
| [cases/W7-5.json](cases/W7-5.json) | 从外部结束 Worker、Worker 自己崩溃、服务被强杀再重启；崩溃前后各任务的状态和恢复日志 |
| [api/](api/) | 四个接口的请求与响应：`create-201`、`create-200-replay`、`create-409-conflict`、`create-429-queue-full`、`create-400-unregistered`、`get-200-running`、`get-200-terminal`、`get-200-interrupted`、`get-404`、`cancel-200-queued`、`cancel-200-stopped-at-its-safe-point`、`cancel-200-process-tree-ended`、`cancel-409-already-finished` |
| [sse/W7-3-connection-1.txt](sse/W7-3-connection-1.txt) / [sse/W7-3-connection-2.txt](sse/W7-3-connection-2.txt) | 断线前那一次连接、重连那一次连接，线路上收到的原文 |
| [timeline/task-timeline.md](timeline/task-timeline.md) / [timeline/task-timeline.json](timeline/task-timeline.json) | 任务时序图：一次订阅（断线与续传）、一次取消（Worker 自己停下）、宽限时间过了之后的清理；由实测记录生成 |
| [java-tests.json](java-tests.json) / [java_tests_output.txt](java_tests_output.txt) | `aicoder-server` 的测试套件：37 个用例逐个的结果（用的哪种 Worker、用时），以及完整输出 |
| [stop_file_tests_before_fix.txt](stop_file_tests_before_fix.txt) | 停止文件的契约测试在实现之前的输出：3 个失败、1 个通过 |
| [w7_python_tests_output.txt](w7_python_tests_output.txt) | 实现之后 `aicoder/tests/test_exec.py`：32 个通过 |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 最终全量回归（含真实工具链用例）：2265 passed |
| [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) | 改动前的全量回归：2261 passed（W6 结束时的那一次） |
| [ruff_gate.txt](ruff_gate.txt) / [tui_checks.txt](tui_checks.txt) | CI 语法门禁；TUI typecheck / test / build（TUI 代码没有改动） |
| [sanitize_output.py](sanitize_output.py) | 把手工录下的原始输出去掉颜色码并脱敏：`python sanitize_output.py <raw> <out>` |

## 通过条件

| 用例 | 通过条件 | 结果 |
|---|---|---|
| W7-1 | 十个请求只有一个任务；一次新建、九次重放；只起一个 Worker；同键不同内容是冲突 | 4 / 4 |
| W7-2 | 两个样例确实同时运行；输出不混；超容量明确拒绝且不留痕迹；未登记的路径不起进程 | 4 / 4 |
| W7-3 | 第 3 条之后断线；凭最后的序号重连；去重后与数据库序列一致；无缺口；终态一次 | 5 / 5 |
| W7-4 | 排队的不启动；运行中的先停后确认；超时清理进程树；之后无新写入；迟到成功不覆盖终态；自己停下时结局是 Worker 自己的 | 6 / 6 |
| W7-5 | 没有可信终态就是 interrupted；看得到最后事件与原因；不重新提交；崩溃也是；重启后恢复；孤儿被结束；崩溃前的事件都在 | 7 / 7 |

## 几个值得看的读数

- W7-3：断线时任务在运行，重连时也在运行；重连的响应先是一行注释（响应头立刻发出），随后从第 4 条开始；去重后 1～38 与数据库序列逐项相同。
- W7-4：停在 4 秒暂停里的 Worker，取消请求 4.6 秒后返回，结局是它自己的 `cancelled / user_cancelled`；停在 20 秒长命令里的那个，停止文件写下 8 秒之后进程树被结束，原因里写明。
- W7-5：服务被强杀时两个 Worker 进程还活着；重启后的日志是三行恢复记录，两个运行中的任务“its worker was still alive and has been ended”，排队的那一个“was queued”。

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下（都不需要密钥）：

~~~powershell
.venv\Scripts\python.exe docs\stages\evidence\W7\w7_evidence.py
mvn -B -f aicoder-server\pom.xml test
.venv\Scripts\python.exe docs\stages\evidence\W7\baseline_probe.py docs\stages\evidence\W7\baseline_probe_output_after.json
~~~

`w7_evidence.py` 先打包、再在仓库外起服务，约 7 分钟，其中最后一分多钟是 Java 测试套件。不要和别的测试同时运行。服务用的是随机端口，数据库、样例副本和日志都在一个临时目录里，跑完删除。

## 核对时发现并修正的问题

- **把 `cancel_requested` 改成了只读属性。** 运行时在每轮开始时会把它置回 False，于是每一个无人值守的运行都以 `failed / runtime_error` 收场——`test_exec.py` 一下红了 12 个。现在它是“运行时重置的标志，或者停止文件存在”。
- **契约核对器的结论写错了一支。** 流中间有缺口、退出码却对得上时，被当成了可信；这个错误以一个空指针的形式暴露出来。修正之后 `EventStreamVerifierTest` 把 Python 那边的同一批坏流逐个过了一遍。
- **同键的并发请求有七个被 429 拒绝。** 准入检查排在幂等检查前面，同时到达的请求在“还没有这个键”的时候各自去抢队列名额。现在同键的请求一个一个处理。
- **SSE 的响应头要等到第一条事件或心跳。** 没有新事件可发时，客户端会先超时。现在连接一建立就发一行注释。
- **刚被接受的任务会随服务崩溃消失。** 重启测试里，崩溃前 0.2 秒创建的排队任务重启后查不到：H2 默认把写入攒大约半秒再落盘。现在每次提交立刻落盘。
- **一个我自己写错的断言。** 测试要求“从外部结束 Worker 之后，原因里写明一并结束了残留进程”，可它时过时不过。单独实验之后才明白：虚拟环境的 `python.exe` 只是启动器，结束它时解释器和它启动的命令一起结束——服务是对的，没有东西需要清理。断言改成真正要保证的事（状态、进程号、没做完的工作不再做），清理残留的那段逻辑单独用真实进程测（`ProcessesTest`）。
- **证据脚本自己的毛病，都是逐条核对通过条件时暴露的：** 一看到 `op_started` 就动手，而第一条 `op_started` 是写入文件的那次，长暂停要到第 19 条才开始；对运行中的任务做“读到流结束”，一直阻塞到任务跑完；把强杀挪到了等任务结束之后；对未登记路径的原因码要求过严；还抄错过一个键名。另外第一次跑“改动前”的探针时，`aicoder-server/` 已经建了——把目录挪开重跑了一次，读数才是干净的。
