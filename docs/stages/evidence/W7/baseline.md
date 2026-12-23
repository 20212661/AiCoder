# W7 基线

- 记录日期：改动前 2026-12-18，改动后 2026-12-22
- 提交：`0817b128a8c03dbf049466ee78557c035c12a256`（分支 main）加未提交改动（进入 W1 前的改动、W1～W6 的改动）
- 环境：Windows 11 10.0.26300 · Python 3.12.10（`.venv`）· Temurin 21.0.13.1 · Maven 3.9.16 · Spring Boot 3.5.16 · H2 2.3.232 · git 2.56.1
- 进入条件：H16 已通过。探针用真实的 `aicoder exec --json` 子进程逐项确认了 Worker 的启动命令、事件字段和退出码（下面第 1、2 条）。两个隔离的可信样例副本是本阶段建的（`aicoder-server/samples/divider-a`、`divider-b`）。**本机没有配置任何模型密钥**，所以 Worker 全部用脚本模型（`--script`），见 [environment.json](environment.json)。
- 起点回归：改动前全量（含真实工具链用例，`AICODER_REAL_TOOLS=1`）**2261 passed**，即 [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) 那一次，W6 结束时跑的（W6 最终回归之后到 W7 开始之前，工作区只动过文档）。

## 探针

[baseline_probe.py](baseline_probe.py) 只替换模型：Worker 是真实的子进程，工具、文件系统、图、验证器和事件存储都是真实实现。探针只记录观察到的读数，不断言对错，所以同一个脚本在 W7 完成后再跑一遍就得到“之后”一列。

- [baseline_probe_output.json](baseline_probe_output.json)：W7 之前的代码（2026-12-18）
- [baseline_probe_output_after.json](baseline_probe_output_after.json)：W7 之后（2026-12-22）

两列之间探针自己改过四处读数——端点、表名和 SSE 的识别方式原先读不准，另外多报了一个测试数。改动前这几项都是“不存在”，所以不影响“之前”的读数。

## W7 之前的现状

以下都是探针实测。

**Worker（进入条件）**

1. **启动命令可用，退出码与状态一一对应。** `python -m aicoder exec --json --approve edit --script <脚本> "<需求>"`：成功 0、只说修好了而不改 1、需要审批 3、预算用完 5、被强制终止 137、什么都没跑（没有密钥）2。
2. **信封是固定的。** 六个字段顺序一致，`schema_version` 都是 1，第一行 `run_started`，最后一行 `run_finished`，`seq` 连续，`run_id` 和 `task_id` 各只有一个，终态一行。
3. **没有任何请运行停止的通道。** `--stop-file` 不被认识：退出码 2，标准输出一个字都没有，标准错误是 `unrecognized arguments: --stop-file`。唯一的外部办法是强杀：停在暂停里的运行被终止后，退出码 1，19 行，最后一行是 `op_started`，没有终态；`a.txt` 已写入，`b.txt` 没有。

**服务**

4. **没有 `aicoder-server/` 目录**，仓库里没有任何 Java 代码。
5. **CI 的四个任务里没有一个跑 Java 或 Maven。**
6. **文档是空的。** W7.md 的结论是“未执行”，roadmap 的 H19、H20 没有勾选；没有任务服务的说明，exec 协议里没有停止文件。
7. **没有隔离的样例副本，也没有登记列表。**

## 改动前后对照（同一探针）

| 现象 | W7 之前 | W7 之后 |
|---|---|---|
| `aicoder exec --stop-file …` 接一个能完成的任务 | `unrecognized arguments`，退出码 2，标准输出为空 | 退出码 0，22 行，最后一行 `run_finished`，文件修好 |
| 运行停在暂停里时出现停止文件 | 选项不被认识，什么都没跑 | 退出码 6，24 行，最后一行是 `run_finished`，`cancelled / user_cancelled`；`a.txt` 已写，`b.txt` 没有 |
| 从外部强杀停在暂停里的运行 | 退出码 1，19 行，没有终态 | 相同——强杀本来就不产生终态，变化在于服务现在会把它标成 `interrupted` 并写明原因 |
| Java 任务服务 | 没有 | `aicoder-server/`：Spring Boot 3.5.16，28 个主源码文件、13 个测试源码文件、37 个测试方法；`tasks`、`task_events` 两张表；幂等键唯一、未结束任务对工作区唯一、`(run_id, seq)` 唯一；`/tasks` 下的四个接口加 `/health`；SSE |
| CI | backend、tests-core-v16x、tests-regression-v13-v15、tui | 多一个 `server` 任务：Temurin 21，`mvn -B -f aicoder-server/pom.xml test` |
| 文档 | “未执行”，H19、H20 未勾选 | “通过，待验收”，H19、H20 已勾选；[task-service.md](../../../task-service.md)，exec 协议里有停止文件 |
| 样例与登记列表 | 没有隔离副本，没有登记列表 | `aicoder-server/samples/` 下两份隔离副本和登记列表示例 |
