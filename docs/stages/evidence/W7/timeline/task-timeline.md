# 任务时序图

三张图都由 `w7_evidence.py` 从实测的记录生成（[task-timeline.json](task-timeline.json)），不是手画的。时间是相对任务创建时刻的毫秒数；任务是真实的服务进程（`java -jar`）带着真实的 `aicoder exec` Worker（脚本模型）跑出来的。

## 一次订阅：断线与续传（W7-3）

```mermaid
sequenceDiagram
    autonumber
    participant C as 客户端
    participant S as 任务服务（Java）
    participant D as 数据库（H2）
    participant W as Worker（aicoder exec）
    C->>S: POST /tasks [T+0 ms]
    S->>D: tasks：queued，version 1
    S-->>C: 201 Created
    S->>D: queued → running（WHERE version = 1）[T+1 ms]
    S->>W: 启动进程，--stop-file …[T+1 ms]
    W-->>S: 第 1 行 run_started [T+2846 ms]
    S->>D: task_events seq 1
    S-->>C: SSE id:1 event:run_started
    W-->>S: 第 2 行 budget_updated [T+2846 ms]
    S->>D: task_events seq 2
    S-->>C: SSE id:2 event:budget_updated
    W-->>S: 第 3 行 step_started [T+2846 ms]
    S->>D: task_events seq 3
    S-->>C: SSE id:3 event:step_started
    Note over C: 收到第 3 条之后断开 [T+2873 ms]
    C->>S: GET /tasks/{id}/events，Last-Event-ID: 3 [T+2875 ms]
    S-->>C: 响应头立刻发出（注释行 : open）
    S-->>C: 从数据库重放 seq > 3
    Note over W: 暂停 4 秒（python wait.py 4）
    W-->>S: 第 4 行 model_call … [T+2905 ms]
    S-->>C: SSE id:4 …
    W-->>S: 第 38 行 run_finished（unverified / unknown_change_scope）
    S->>D: 终态与最后一条事件，同一个事务 [T+7426 ms]
    S-->>C: SSE id:38，然后流结束 [T+7430 ms]
    C->>S: GET /tasks/{id}
    S-->>C: 200 {status: unverified, eventCount: 38}
```

| T+ms | 谁 | 发生了什么 |
|---:|---|---|
| 0 | 客户端 | POST /tasks；任务建立（queued） |
| 1 | 任务服务 | Worker 启动（running） |
| 2846 | 客户端 | 连接 1 收到第 1 条 run_started |
| 2846 | 客户端 | 连接 1 收到第 2 条 budget_updated |
| 2846 | 客户端 | 连接 1 收到第 3 条 step_started |
| 2873 | 客户端 | 连接 1 断开 |
| 2875 | 客户端 | 连接 2：Last-Event-ID: 3 |
| 2905 | 客户端 | 连接 2 收到第 4 条 model_call |
| 2905 | 客户端 | 连接 2 收到第 5 条 assistant_thought |
| 2905 | 客户端 | 连接 2 收到第 6 条 tool_call |
| 2905 | 客户端 | 连接 2 收到第 7 条 budget_updated |
| 2905 | 客户端 | 连接 2 收到第 8 条 op_started |
| 2905 | 客户端 | 连接 2 收到第 9 条 tool_result |
| 2905 | 客户端 | 连接 2 收到第 10 条 run_checkpoint |
| 2905 | 客户端 | 连接 2 收到第 11 条 verification_suppressed |
| 2905 | 客户端 | 连接 2 收到第 12 条 recovery_routed |
| 2905 | 客户端 | 连接 2 收到第 13 条 budget_updated |
| 2905 | 客户端 | 连接 2 收到第 14 条 step_started |
| 2905 | 客户端 | 连接 2 收到第 15 条 model_call |
| 2905 | 客户端 | 连接 2 收到第 16 条 assistant_thought |
| 2905 | 客户端 | 连接 2 收到第 17 条 tool_call |
| 2905 | 客户端 | 连接 2 收到第 18 条 budget_updated |
| 2921 | 客户端 | 连接 2 收到第 19 条 op_started |
| 7140 | 客户端 | 连接 2 收到第 20 条 tool_result |
| 7155 | 客户端 | 连接 2 收到第 21 条 run_checkpoint |
| 7155 | 客户端 | 连接 2 收到第 22 条 recovery_routed |
| 7155 | 客户端 | 连接 2 收到第 23 条 budget_updated |
| 7155 | 客户端 | 连接 2 收到第 24 条 step_started |
| 7155 | 客户端 | 连接 2 收到第 25 条 model_call |
| 7171 | 客户端 | 连接 2 收到第 26 条 assistant_thought |
| 7171 | 客户端 | 连接 2 收到第 27 条 tool_call |
| 7171 | 客户端 | 连接 2 收到第 28 条 budget_updated |
| 7171 | 客户端 | 连接 2 收到第 29 条 op_started |
| 7187 | 客户端 | 连接 2 收到第 30 条 tool_result |
| 7187 | 客户端 | 连接 2 收到第 31 条 run_checkpoint |
| 7187 | 客户端 | 连接 2 收到第 32 条 verification_suppressed |
| 7187 | 客户端 | 连接 2 收到第 33 条 recovery_routed |
| 7202 | 客户端 | 连接 2 收到第 34 条 budget_updated |
| 7202 | 客户端 | 连接 2 收到第 35 条 step_started |
| 7202 | 客户端 | 连接 2 收到第 36 条 model_call |
| 7202 | 客户端 | 连接 2 收到第 37 条 step_finished |
| 7421 | 客户端 | 连接 2 收到第 38 条 run_finished |
| 7426 | 任务服务 | 终态 unverified / unknown_change_scope |
| 7430 | 客户端 | 流结束 |

## 一次取消：先请求，Worker 自己停下（W7-4）

Worker 正停在 4 秒的暂停里。停止文件写下之后，它在下一个安全点——暂停结束、第二次写入之前——以 `cancelled` 结束，退出码 6。`b.txt` 从未被写入。

```mermaid
sequenceDiagram
    autonumber
    participant C as 客户端
    participant S as 任务服务（Java）
    participant D as 数据库（H2）
    participant W as Worker（aicoder exec）
    S->>W: Worker 启动；随后写入 a.txt，进入 4 秒的暂停 [T+2 ms]
    C->>S: POST /tasks/{id}/cancel [T+3088 ms]
    S->>D: running → cancelling（版本加一） [T+3088 ms]
    S->>W: 写停止文件：请求正常停止 [T+3117 ms]
    W->>S: 暂停结束，下一个安全点看到停止请求：run_finished cancelled / user_cancelled [T+7585 ms]
    S->>D: cancelling → cancelled，终态事件，同一个事务 [T+7585 ms]
    S->>C: 200 {status: cancelled}——取消被确认 [T+7645 ms]
```

| T+ms | 从 | 到 | 发生了什么 |
|---:|---|---|---|
| 2 | 任务服务（Java） | Worker（aicoder exec） | Worker 启动；随后写入 a.txt，进入 4 秒的暂停 |
| 3088 | 客户端 | 任务服务（Java） | POST /tasks/{id}/cancel |
| 3088 | 任务服务（Java） | 数据库（H2） | running → cancelling（版本加一） |
| 3117 | 任务服务（Java） | Worker（aicoder exec） | 写停止文件：请求正常停止 |
| 7585 | Worker（aicoder exec） | 任务服务（Java） | 暂停结束，下一个安全点看到停止请求：run_finished cancelled / user_cancelled |
| 7585 | 任务服务（Java） | 数据库（H2） | cancelling → cancelled，终态事件，同一个事务 |
| 7645 | 任务服务（Java） | 客户端 | 200 {status: cancelled}——取消被确认 |

## 宽限时间过了还不停：清理进程树（W7-4）

Worker 停在 20 秒的长命令里，看不到停止请求。宽限时间过去之后服务结束它的整棵进程树，以 `cancelled / cancelled_by_user` 结案，理由里写明是怎么停的。`b.txt` 同样从未被写入。

```mermaid
sequenceDiagram
    autonumber
    participant C as 客户端
    participant S as 任务服务（Java）
    participant D as 数据库（H2）
    participant W as Worker（停在长命令里）
    C->>S: POST /tasks/{id}/cancel [T+3009 ms]
    S->>W: 写停止文件；Worker 停在 20 秒的长命令里，不会很快停下 [T+3036 ms]
    S->>S: 宽限 8 秒过去，它没有停 [T+11067 ms]
    S->>W: 结束整棵进程树（没有终态） [T+11077 ms]
    S->>D: cancelling → cancelled（cancelled_by_user），理由写明已结束进程树 [T+11077 ms]
    S->>C: 200 {status: cancelled} [T+11093 ms]
```

| T+ms | 从 | 到 | 发生了什么 |
|---:|---|---|---|
| 3009 | 客户端 | 任务服务（Java） | POST /tasks/{id}/cancel |
| 3036 | 任务服务（Java） | Worker（aicoder exec） | 写停止文件；Worker 停在 20 秒的长命令里，不会很快停下 |
| 11067 | 任务服务（Java） | 任务服务（Java） | 宽限 8 秒过去，它没有停 |
| 11077 | 任务服务（Java） | Worker（aicoder exec） | 结束整棵进程树（没有终态） |
| 11077 | 任务服务（Java） | 数据库（H2） | cancelling → cancelled（cancelled_by_user），理由写明已结束进程树 |
| 11093 | 任务服务（Java） | 客户端 | 200 {status: cancelled} |
