# W5-5 — 待审批时退出，之后输入一条普通消息

- 脚本：`create notes.txt`；工作区是独立的 Git 临时仓库；只替换模型
- 终止点：`waiting_approval`（while waiting for the user's approval），子进程退出码 137
- 用户原有的未提交改动：无
- 日志里只有意图、没有开始记录：它从未获得授权；普通消息开的是新任务

## 中断时的事件日志

| seq | 事件 | 内容 |
|---:|---|---|
| 1 | `run_started` | run run-4b85ce82ed20 |
| 2 | `budget_updated` | model_calls → used {"model_calls": 1, "tool_calls": 0, "repairs": 0, "seconds": 1.047} |
| 3 | `step_started` |  |
| 4 | `model_call` |  |
| 5 | `tool_call` | write_file tc_0_0 — intent: {"path": "notes.txt", "content": "line one\nline two\n"} |

## 中断时磁盘上的文件

```json
{
 "files": {
  "notes.txt": "-"
 },
 "index": {
  "staged.txt": "-",
  "unstaged.txt": "-",
  "untracked.txt": "-"
 },
 "git_status": []
}
```

## 重启后 `/resume-task` 打印的报告

```
Done.
done
[run] failed — missing: 要求修改代码，但没有任何有效变更 (要求修改代码，但运行结束时没有任何有效变更。)
usage: 2 model calls, 0 tool calls, ~181 in / ~2 out (estimated)
Interrupted task still open: “create notes.txt” (run run-4b85ce82ed20, 1 operation(s) without a result). A plain message starts a new task and approves none of it. Continue it with: /resume-task run-4b85ce82ed20
```

## 恢复后这一次尝试的结果

```json
{
 "run_id": "run-190fb020dcc1",
 "status": "failed",
 "finish_reason": "requirement_unmet",
 "reason": "要求修改代码，但运行结束时没有任何有效变更。",
 "changed_files": {},
 "unresolved_changes": 0,
 "resumed_from": "",
 "budget_used": {
  "model_calls": 2,
  "tool_calls": 0,
  "repairs": 0,
  "seconds": 0.032
 },
 "tool_calls": 0
}
```

## 恢复后的磁盘

```json
{
 "files": {
  "notes.txt": "-"
 },
 "index": {
  "staged.txt": "-",
  "unstaged.txt": "-",
  "untracked.txt": "-"
 },
 "git_status": []
}
```
