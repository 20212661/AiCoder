# RPC 协议文档

## 概述

aicoder 后端（Python）与 aicoder-tui 前端（TypeScript）通过 **JSON-RPC 2.0 over stdio** 通信。

- **传输层**: Python 子进程 stdin/stdout，每行一个 JSON 消息
- **字符编码**: UTF-8（前后端均强制）
- **启动**: TUI spawn `python -m aicoder --serve`，后端输出第一条 `ready` notification 后开始交互
- **stderr**: 后端调试日志输出到 stderr，不参与 JSON-RPC 协议

## 协议文件对照

| 方向 | Python | TypeScript |
|------|--------|------------|
| 传输 | `aicoder/rpc_io.py` | `aicoder-tui/src/rpc/transport.ts` |
| 协议类型 | `aicoder/harness/progress.py`（运行通知的构造） | `aicoder-tui/src/rpc/protocol.ts` |
| 方法绑定 | `aicoder/rpc_io.py` `_handle_request()` | `aicoder-tui/src/rpc/methods.ts` |
| 消息分发 | `JsonRpcIO` | `aicoder-tui/src/rpc/client.ts` |
| 状态管理 | `JsonRpcIO.serve()` | `aicoder-tui/src/hooks/useBackend.ts` |
| 运行状态 | 事件存储（`aicoder/events/store.py`，每个事件带 `run_id`、`seq`） | `aicoder-tui/src/stores/runStore.ts`（按 `run_id` + `seq` 去重） |

---

## 后端 → TUI 通知（Notification）

后端单向推送，无需 TUI 回复。

### `ready`
后端启动完成。
```json
{"jsonrpc":"2.0","method":"ready","params":{"model":"claude-sonnet-4-6","planMode":false,"mode":"act","yolo":false,"phase":"idle"}}
```

### `status/update`
状态变更广播。`phase` 为 `idle` 只表示后端当前不忙；一次运行的结局由 [`run/finished`](#run-finished) 给出。
```json
{"jsonrpc":"2.0","method":"status/update","params":{"model":"claude-sonnet-4-6","planMode":false,"mode":"act","yolo":false,"phase":"planning"}}
```
**phase 取值**: `"idle"` | `"planning"` | `"acting"` | `"sniffing"`

### `input/request`
请求用户输入，附带上下文信息。
```json
{"jsonrpc":"2.0","method":"input/request","params":{"root":"/path/to/project","inchat_files":["main.py"],"addable_files":["utils.py"],"commands":["/help","/clear"]}}
```

### `stream/token`
流式输出 token。
```json
{"jsonrpc":"2.0","method":"stream/token","params":{"text":"Hello"}}
```

### `stream/finalize`
流式输出完成。
```json
{"jsonrpc":"2.0","method":"stream/finalize","params":{"text":"full response text","is_intermediate":false}}
```

### `assistant/output`
非流式完整输出。
```json
{"jsonrpc":"2.0","method":"assistant/output","params":{"text":"complete response"}}
```

### `tool/call_started`
工具调用开始。
```json
{"jsonrpc":"2.0","method":"tool/call_started","params":{"tool":"write_file","args":{"path":"main.py","content":"..."}}}
```

### `tool/call_finished`
工具调用结束。
```json
{"jsonrpc":"2.0","method":"tool/call_finished","params":{"tool":"write_file","result":"File written","success":true}}
```

### `tool/output`
工具执行中间输出。
```json
{"jsonrpc":"2.0","method":"tool/output","params":{"message":"Running lint...","bold":false}}
```

### `tool/error`
工具执行错误。
```json
{"jsonrpc":"2.0","method":"tool/error","params":{"message":"File not found"}}
```

### `tool/warning`
工具执行警告。
```json
{"jsonrpc":"2.0","method":"tool/warning","params":{"message":"Deprecated API used"}}
```

### `approval/request`
文件编辑/危险操作审批请求。TUI 需回 `approval/respond`。
```json
{"jsonrpc":"2.0","method":"approval/request","params":{"id":"uuid-123","question":"Allow write to main.py?","diff":"--- a/main.py\n+++ b/main.py\n..."}}
```

### `confirm/ask`
确认对话。TUI 需回 `confirm/respond`。
```json
{"jsonrpc":"2.0","method":"confirm/ask","params":{"id":"uuid-456","question":"Continue?","default":"y"}}
```

### `error`
后端运行时错误。
```json
{"jsonrpc":"2.0","method":"error","params":{"message":"API rate limit exceeded"}}
```

### `shutdown`
后端即将退出。
```json
{"jsonrpc":"2.0","method":"shutdown","params":{}}
```

### 运行通知（W4 / H12）

一次运行（用户的一条输入对应一次 `run`）在 JSON-RPC 上是四类通知。它们都带 **`run_id`**（这一次尝试的标识）和 **`seq`**（该事件在本次运行事件存储里的序号，从 1 起递增），外加 `turn_id`。

去重规则（TUI 的 `runStore` 就是这么做的）：

| 收到的通知 | 处理 |
|---|---|
| `run_id` 不是当前运行的 | 丢弃——是上一次运行的迟到事件 |
| `seq` 不大于该运行已应用的最大 `seq` | 丢弃——是重放 |
| 当前运行已结束（已收到 `run/finished`） | 丢弃——结果不回退 |
| `run/started` 且 `run_id` 与当前相同 | 丢弃——重放 |

`status/update` 的 `phase: "idle"` **只表示后端空闲**，不表示运行成功或结束。运行如何结束只看 `run/finished`；后端在 `run/finished` 之前退出时，TUI 把该运行标为 `interrupted`（这是 TUI 自己的状态，后端不会发送）。

#### `run/started`
运行开始。`budget` 是本次运行的各项上限（`null` 表示未配置、取默认值）。
```json
{"jsonrpc":"2.0","method":"run/started","params":{"run_id":"run-1a2b3c4d5e6f","seq":1,"session_id":"…","task_id":"…","turn_id":"…","goal":"fix calc.py","expect_change":true,"required_checks":["syntax_check","type_check","project_tests"],"budget":{"max_model_calls":12,"max_tool_calls":60,"max_repairs":2,"max_seconds":900,"max_stall_repeats":3,"stall_warn_at":2},"started_at":1797500000.0}}
```

#### `run/progress`
运行进行中，每一个会改变“当前步骤”或计数的事件发一条：模型调用、工具调用与结果、验证、恢复、预算拒绝、停滞提示、上下文压缩。计数来自事件本身，每个事件只计一次。

| 字段 | 含义 |
|---|---|
| `step` | `thinking` / `model` / `tool` / `verifying` / `recovery` / `budget` / `context` |
| `detail` | 当前这一步在做什么，一句话 |
| `model_calls` / `tool_calls` | 已发生的调用次数 |
| `changed_files` / `changes` | 本次运行改过的文件，及各自是 `created` / `modified` / `deleted` |
| `checks` | 每个检查的最新结果（按 `task_id` 去重），字段见 `verification/result` |
| `usage` | `model_calls`、`tool_calls`、`input_tokens`、`output_tokens`、`token_quality`（`measured` / `estimated` / `unknown`）、`model_attempts`、`unknown_calls`、`cost_usd`；未知时 token 为 `null` |
| `budget` | `limits`、`used`、`remaining`、`stopped`（`""` 表示预算未用完，否则是 `model_calls` / `tool_calls` / `time` / `stalled`）、`stall` |

```json
{"jsonrpc":"2.0","method":"run/progress","params":{"run_id":"run-1a2b3c4d5e6f","seq":7,"turn_id":"…","step":"tool","iteration":0,"detail":"edit_file ✓ Tool 'edit_file' succeeded.","model_calls":1,"tool_calls":1,"changed_files":["calc.py"],"changes":{"calc.py":"modified"},"checks":[],"usage":{"model_calls":1,"tool_calls":1,"input_tokens":77,"output_tokens":28,"cost_usd":null,"token_quality":"estimated","model_attempts":1,"unknown_calls":0},"budget":{"limits":{"max_model_calls":12,"max_tool_calls":60,"max_repairs":2,"max_seconds":900,"max_stall_repeats":3,"stall_warn_at":2},"used":{"model_calls":1,"tool_calls":1,"repairs":0,"seconds":0.4},"remaining":{"model_calls":11,"tool_calls":59,"seconds":899.6},"stopped":"","stall":{"repeats":0,"action":"","limit":3,"warn_at":2}}}}
```

#### `verification/result`
一条检查结果。`check` 是有界视图：结论、原因、绑定的文件版本、失败用例（最多 20 条，每条文本截到 300 字符）、输出预览（400 字符）——不是整份日志。
```json
{"jsonrpc":"2.0","method":"verification/result","params":{"run_id":"run-1a2b3c4d5e6f","seq":10,"turn_id":"…","check":{"task_id":"syntax_check","status":"failed","required":true,"exit_code":1,"reason":"","error_message":"SyntaxError: invalid syntax","files":{"calc.py":"<sha256>"},"project":"","duration_ms":120,"reused":false,"failures":[{"test":"","kind":"failed","message":"SyntaxError: invalid syntax","location":"calc.py:1"}],"output_preview":"…"}}}
```

#### `run/finished`
终态，**每次运行恰好一条**，内容就是运行时的 `RunResult`（`aicoder/harness/result.py`）：`status`（`succeeded` / `failed` / `blocked` / `unverified` / `budget_exhausted` / `cancelled`）、`finish_reason`、`reason`、`changed_files`（路径 → 最终版本 sha256）、`checks`、`unmet`、`rejected`、`usage`、`budget`、`repair_rounds`、`commit`。CLI 在运行结束后打印的 `[run] …` 行与这里的 `status` / `reason` 是同一个来源。

它不保证是流的最后一条：之后还会有 `status/update`（`idle`）和可能的 `tool/error`（例如 LLM 失败的提示）。
```json
{"jsonrpc":"2.0","method":"run/finished","params":{"run_id":"run-1a2b3c4d5e6f","seq":19,"turn_id":"…","result":{"run_id":"run-1a2b3c4d5e6f","status":"succeeded","finish_reason":"checks_passed","reason":"所有必需检查在最终版本上通过。","changed_files":{"calc.py":"<sha256>"},"checks":[],"unmet":[],"usage":{"model_calls":2,"tool_calls":1,"input_tokens":165,"output_tokens":29,"cost_usd":null,"token_quality":"estimated","model_attempts":2,"unknown_calls":0},"budget":{"limits":{},"used":{},"remaining":{},"stopped":"","stall":{}},"repair_rounds":0}}}
```

### 中断与接续（W5 / H13–H15）

进程在运行中终止后，下一次启动靠会话日志接续任务，不靠任何挂起的图状态。

- **`run/started` 多带四个字段**：`pid`（运行它的进程）、`resumed_from`（这一次尝试接续的是哪一次；新任务为空）、`baseline`（运行前工作区的未提交状态：`staged` / `unstaged` / `untracked` 各是“路径 → 摘要”，只有摘要、没有内容；没有 Git 仓库时没有这个字段）和 `user_dirty_paths`。
- **`run/finished.result.resumed_from`** 同上。被接续的那次中断尝试会由下一个进程补一条 `run/finished`：`status: "failed"`、`finish_reason: "interrupted"`，`changed_files` 是核实过已经落盘的文件。每次尝试仍然恰好一条。
- **`run/progress` 多三种 `detail`**：`op_started` 事件（有副作用的操作在动第一个字节之前落盘的记录）发一条 `step: "tool"`，如 `write_file calc.py: recorded before it runs`；被策略或用户拒绝的调用现在也有一条 `tool_skipped`（`X not executed: …`）；接续时被跳过的操作是 `checkpoint_skip`（`X: already done before the interruption`）。`run_checkpoint` 事件不发通知。
- **`seq` 在一个会话文件内单调递增**：新进程接着同一会话日志的编号往下数，不再从 1 开始；`(run_id, seq)` 的去重规则不变。
- **审批只走 `approval/request` / `confirm/ask`**。不再有 LangGraph 原生中断：一条普通消息不会接续、也不会批准任何挂起的操作。接续中断的任务要用斜杠命令 `/resume-task`（和别的斜杠命令一样经 `input/submit` 发送），它打印的报告经 `tool/output` 到达 TUI；结果未知的 Shell 命令在重跑之前会有明确的 `confirm/ask`。中断的运行上一次留下的文件摘要不匹配时，报告里有一条冲突，文件保持用户的内容。

---

## TUI → 后端请求（Request）

TUI 发送带 `id` 的请求，后端回复对应 response。

### `input/submit`
提交用户输入。
```json
→ {"jsonrpc":"2.0","id":1,"method":"input/submit","params":{"text":"fix the bug"}}
← {"jsonrpc":"2.0","id":1,"result":{"status":"ok"}}
```

### `cancel/generation`
取消当前生成。
```json
→ {"jsonrpc":"2.0","id":2,"method":"cancel/generation","params":{}}
← {"jsonrpc":"2.0","id":2,"result":{"status":"ok"}}
```

### `approval/respond`
回复审批请求。
```json
→ {"jsonrpc":"2.0","id":3,"method":"approval/respond","params":{"id":"uuid-123","approved":true}}
← {"jsonrpc":"2.0","id":3,"result":{"status":"ok"}}
```

### `confirm/respond`
回复确认对话。
```json
→ {"jsonrpc":"2.0","id":4,"method":"confirm/respond","params":{"id":"uuid-456","confirmed":true}}
← {"jsonrpc":"2.0","id":4,"result":{"status":"ok"}}
```

### `model/list`
列出可用模型。
```json
→ {"jsonrpc":"2.0","id":5,"method":"model/list","params":{}}
← {"jsonrpc":"2.0","id":5,"result":{"models":["claude-sonnet-4-6","claude-opus-4-7"],"currentModel":"claude-sonnet-4-6"}}
```

### `model/switch`
切换模型。
```json
→ {"jsonrpc":"2.0","id":6,"method":"model/switch","params":{"model":"claude-opus-4-7"}}
← {"jsonrpc":"2.0","id":6,"result":{"status":"ok"}}
```

### `session/list`
列出历史会话。
```json
→ {"jsonrpc":"2.0","id":7,"method":"session/list","params":{}}
← {"jsonrpc":"2.0","id":7,"result":[{"id":"abc","title":"Bug fix","created":"2026-01-01"}]}
```

### `session/new`
新建会话（等同 `/clear`）。
```json
→ {"jsonrpc":"2.0","id":8,"method":"session/new","params":{}}
← {"jsonrpc":"2.0","id":8,"result":{"status":"ok"}}
```

### `session/resume`
恢复历史会话。
```json
→ {"jsonrpc":"2.0","id":9,"method":"session/resume","params":{"id":"abc"}}
← {"jsonrpc":"2.0","id":9,"result":{"status":"ok"}}
```

---

## 前后端一致性对照

| 字段 | Python 端 | TS 端 | 一致 |
|------|-----------|-------|------|
| `approval/request.id` | `uuid4()` string | `{ id: string }` | ✅ |
| `approval/respond.approved` | `bool` | `boolean` | ✅ |
| `confirm/ask.id` | `uuid4()` string | `{ id: string }` | ✅ |
| `confirm/ask.default` | `"y"` string | 缺少 `default` 字段 | ⚠️ |
| `confirm/respond.confirmed` | `bool` | `boolean` | ✅ |
| `model/list` response | `{ models, currentModel }` | `ModelListResponse` | ✅ |
| `status/update.phase` | `"idle"/"planning"/"acting"` | `string` | ✅ |
| `status/update.mode` | `"plan"/"act"` | `"plan" | "act"` | ✅ |
| `stream/finalize.is_intermediate` | `bool` | `boolean` | ✅ |
| `tool/call_finished.success` | `bool` | `boolean` | ✅ |
| `tool/warning` | 后端有发送 | TS 有监听 | ✅ |
| `run/*`、`verification/result` 的 `run_id`、`seq` | `str`、`int`（`events/store.py` 逐条编号） | `string`、`number`（`runStore.ts` 据此去重） | ✅ |
| `run/finished.result` | `RunResult.to_dict()` | `RunResultPayload` | ✅ |
| `run/started` / `run/finished.result` 的 `resumed_from`、`pid`、`baseline`、`user_dirty_paths` | 后端有发送（W5） | TS 类型未声明，忽略 | ⚠️ |
| `usage.token_quality` | `measured` / `estimated` / `unknown`，未知时 token 为 `null` | `UsagePayload`（缺 `token_quality` 时按 W4 之前的记录推断） | ✅ |
| `user_input` | 后端有（log_only时跳过） | TS 无监听 | N/A |
| `parse_error` | 后端有发送 | TS 无监听 | N/A |

## 已知差异

1. **`confirm/ask.default`** — Python 发送 `default` 字段，但 TS `BackendNotifications` 类型未声明。建议补齐。
2. **`user_input`** — Python 在 `log_only=False` 时发送，TS 未监听。当前无影响。
3. **`parse_error`** — Python 在 JSON 解析失败时发送，TS 未监听。建议补齐用于错误展示。
