# W5-4 — 中断后用户编辑同一文件（终止点 before_write）

- 脚本：`add g() to log.py`；工作区是独立的 Git 临时仓库；只替换模型
- 终止点：`before_write`（after op_started, before the first byte was written），子进程退出码 137
- 用户原有的未提交改动：已暂存 / 未暂存 / 未跟踪各一个
- 另预置三类 Git 变更：`staged.txt`（已暂存）、`unstaged.txt`（未暂存）、`untracked.txt`（未跟踪）

## 中断时的事件日志

| seq | 事件 | 内容 |
|---:|---|---|
| 1 | `run_started` | run run-f0119c0b42b9 |
| 2 | `budget_updated` | model_calls → used {"model_calls": 1, "tool_calls": 0, "repairs": 0, "seconds": 1.125} |
| 3 | `step_started` |  |
| 4 | `model_call` |  |
| 5 | `tool_call` | edit_file tc_0_0 — intent: {"path": "log.py", "search": "    return 1\n", "replace": "    return 1\n\n\ndef g():\n    |
| 6 | `budget_updated` | tool_calls → used {"model_calls": 1, "tool_calls": 1, "repairs": 0, "seconds": 10.703} |
| 7 | `op_started` | edit_file tc_0_0 — start recorded: log.py: before 2f02d7e80400, will be 5003bd7c9453 |

## 中断时磁盘上的文件

```json
{
 "files": {
  "log.py": "407558c0cd12"
 },
 "index": {
  "staged.txt": "c16536a72c4b",
  "unstaged.txt": "d3a90e8aa378",
  "untracked.txt": "-"
 },
 "git_status": [
  " M log.py",
  "M  staged.txt",
  " M unstaged.txt",
  "?? untracked.txt"
 ]
}
```

## 重启后 `/resume-task` 打印的报告

```
Interrupted task task-84b70ab17b4c (run run-f0119c0b42b9, session w5-50d71e5c03) — goal: add g() to log.py
  stopped after iteration 1 at event seq 7 (no checkpoint was written; the whole log was replayed)
  completed steps (0):
  pending actions (1):
    - edit_file log.py: outcome unknown — NOT re-run unless you say so
  remaining budget: model calls 1/12, tool calls 1/60, time 11/900.0 s — what the interrupted attempt used is not given back
  conflicts (1):
    - log.py: changed since the run last saw it (recorded 2f02d7e80400, now 407558c0cd12, about edit_file) — the current content is kept, nothing is overwritten
  your uncommitted files, kept and not touched (3): staged.txt (staged), unstaged.txt (unstaged), untracked.txt (untracked)
[run] failed — missing: 要求修改代码，但没有任何有效变更; 1 条 shell 命令可能修改了文件，变更范围未知 (要求修改代码，但运行结束时没有任何有效变更。)
usage: 0 model calls, 1 tool call, tokens unknown
```

## 恢复后新增的事件

| seq | 事件 | 内容 |
|---:|---|---|
| 8 | `run_finished` | failed / interrupted; changed  |
| 9 | `run_started` | run run-e35152205c36, continues run-f0119c0b42b9 |
| 10 | `run_finished` | failed / requirement_unmet; changed  |

## 恢复后这一次尝试的结果

```json
{
 "run_id": "run-e35152205c36",
 "status": "failed",
 "finish_reason": "requirement_unmet",
 "reason": "要求修改代码，但运行结束时没有任何有效变更。",
 "changed_files": {},
 "unresolved_changes": 1,
 "resumed_from": "run-f0119c0b42b9",
 "budget_used": {
  "model_calls": 1,
  "tool_calls": 1,
  "repairs": 0,
  "seconds": 0.015
 },
 "tool_calls": 1
}
```

## 恢复后的磁盘

```json
{
 "files": {
  "log.py": "407558c0cd12"
 },
 "index": {
  "staged.txt": "c16536a72c4b",
  "unstaged.txt": "d3a90e8aa378",
  "untracked.txt": "-"
 },
 "git_status": [
  " M log.py",
  "M  staged.txt",
  " M unstaged.txt",
  "?? untracked.txt"
 ]
}
```
