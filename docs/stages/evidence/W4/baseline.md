# W4 基线

- 记录日期：2026-12-17
- 提交：`0817b128a8c03dbf049466ee78557c035c12a256`（分支 main）加未提交改动（进入 W1 前的改动、W1～W3 的改动）
- 环境：Windows 10.0.26300 x64 · Python 3.12.10（`.venv`）· pytest 9.2.0 · langgraph 1.3.3 · litellm 1.113.5 · Node v26.12.1
- 进入条件：W2 提供 `run_id` 和终态（`run_started` / `run_finished`，见 [W2 证据](../W2/README.md)）；W3 提供可重放的失败→修复轨迹（`cases/W3-3-*.json` 与会话事件文件，见 [W3 证据](../W3/README.md)）
- 起点回归：改动前全量 **2026 passed、6 skipped**（[baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt)），与 W3 结束时相同

## 探针

[baseline_probe.py](baseline_probe.py) 在改动前的代码上运行，输出 [baseline_probe_output.json](baseline_probe_output.json)。只替换模型；工具、文件系统、图、验证器、事件存储和 RPC IO 都是真实实现。W4 完成后用同一个探针再跑一遍，得到“之后”一列（`baseline_probe_output_after.json`）。

## W4 之前的现状

以下都是探针实测，不是读代码的推断。

**预算**

1. **模型调用上限是写死的 5，改不了。** 超过后 `budget_exhausted / loops_exhausted`，终态一次。没有任何运行时入口可以把它设成别的数。
2. **上限会被突破。** 模型第 5 次调用回 “Done.” 却没有改文件，判定器按 W2 的规则发了一条“请修改”提醒，于是有了第 6 次模型调用，结果里写着“循环预算用完（6/5 轮）”。
3. **没有工具调用上限，也没有时间上限。** 一轮响应里发 3 个工具调用就执行 3 个。
4. **工具调用数少记。** CoT Runner 一条响应里的 3 个工具调用都执行了，用量里只记 1 个（只给第一个调用发了 `tool_call` 事件，后续结果也不落事件）。
5. **LangGraph 的步数上限没有显式传入。** 40 轮预算直接驱动图，约 281 步跑完没有触发 `GraphRecursionError`——1.3.3 的默认上限实际不起约束作用；但也意味着“步数上限”与预算之间没有任何显式协调。

**用量**

6. **LLM 请求全部失败时，用量显示为真实的 0。** 向服务商发了 3 次请求（3 次重试），结果是 `model_calls: 0, input_tokens: 0, output_tokens: 0, estimated: false`，一条 `model_call` 事件都没有。
7. **重试不留痕。** 第一次失败、第二次成功的调用，事件里和“一次就成功”完全一样。
8. **没有“未知”这一档。** `RunResult` 不带用量记录时读出来是 0；`model_call` 事件缺 token 字段时记 0；`aicoder trace` 的汇总同样记 0。
9. **事件重放会翻倍。** 同一批事件喂两遍，调用数、token、费用都是两倍。
10. **CLI 不显示用量。** 运行结束后只有一行 `[run] succeeded — 1 file(s) changed (…)`，没有任何 token 或调用次数。

**停滞**

11. **没有停滞检测。** 同一个 `search_files` 做 6 遍、结果一模一样：没有任何提示，直到 5 轮上限才停。把已经在磁盘上的内容原样写 4 遍：没有任何版本变化，也没有提示，6 次模型调用后以 `failed / requirement_unmet` 结束。

**上下文**

12. **一次长输出就挤掉一切。** 窗口 12000、预留 4096。读一个 30 KB 的文件之后，CoT 和 Function Calling 两条 Runner 的后续每次请求都只剩 **22 个 token 的一行摘要**：任务目标没了，刚读到的结果没了。原因是 `_trim_messages` 的第一层让 `ChatSummary` 递归摘要，最后退化成 `summarize_all`，整段对话换成一句话。
13. **摘要调用不计费。** 上述过程里摘要模型被调用了 5 次（之后每次模型调用各一次），`usage.model_calls` 里没有它们，也不占任何预算。
14. **裁剪会拆散调用与结果的配对。** FC 历史裁到 350 token 后，保留下来的开头是两条没有对应调用的 `tool` 消息；摘要替换保留最后几条时同样留下 1 条孤立的 `tool` 消息。
15. **工具日志预算只在历史层生效。** `tool_trace_tokens` 是 8000，一次打包实际发出了 10044 个 token 的工具输出；当前运行里的工具输出不受任何预算约束。
16. **不记录裁剪原因。** `_layer_trace` 里只有聚焦文件的 before / after 两个数，没有丢掉了什么、为什么。

**RPC 与 TUI**

17. **三种结局在 RPC 上无法区分。** 成功、失败、预算耗尽三次运行，通知的方法集合完全相同（`agent/step`、`stream/*`、`tool/*`），没有任何一条通知携带运行状态；`status/update` 的 `idle` 是唯一的“结束”信号。
18. **事件没有序号，通知没有 run_id。** 持久化事件只有 `event_id`、`run_id` 等 7 个字段，没有可用于去重的序号。
19. **TUI 没有 runStore。** `protocol.ts` 不认识任何 `run/*` 通知；状态栏空闲时显示 `● ready`，不显示用量、检查结果或停止原因。

**顺带发现**

20. **`read_file` 不传 `end_line` 时只返回 1 行。** 300 行的文件返回第 1 行加一句 “Showing lines 1-1 of 300”。工具说明写的是默认读 500 行，代码里的 `DEFAULT_MAX_LINES` 也是 500，但 `_parse_int` 对缺失值的兜底把“读到末尾”变成了“读到第 1 行”。HEAD 里就是这样；W1～W3 的用例用的都是单行文件。真实模型会因此一行一行地读文件，每次读都消耗一次模型调用。它也直接挡住“构造长工具输出”，所以本轮一并修掉。
