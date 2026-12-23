# W5-4 — 中断后用户编辑同一文件（终止点 before_checkpoint）

- 脚本：`add g() to log.py`；工作区是独立的 Git 临时仓库；只替换模型
- 终止点：`before_checkpoint`（after the result event, before the checkpoint），子进程退出码 137
- 用户原有的未提交改动：已暂存 / 未暂存 / 未跟踪各一个
- 另预置三类 Git 变更：`staged.txt`（已暂存）、`unstaged.txt`（未暂存）、`untracked.txt`（未跟踪）

## 中断时的事件日志

| seq | 事件 | 内容 |
|---:|---|---|
| 1 | `run_started` | run run-739e71eaf816 |
| 2 | `budget_updated` | model_calls → used {"model_calls": 1, "tool_calls": 0, "repairs": 0, "seconds": 1.484} |
| 3 | `step_started` |  |
| 4 | `model_call` |  |
| 5 | `tool_call` | edit_file tc_0_0 — intent: {"path": "log.py", "search": "    return 1\n", "replace": "    return 1\n\n\ndef g():\n    |
| 6 | `budget_updated` | tool_calls → used {"model_calls": 1, "tool_calls": 1, "repairs": 0, "seconds": 12.359} |
| 7 | `op_started` | edit_file tc_0_0 — start recorded: log.py: before 2f02d7e80400, will be 5003bd7c9453 |
| 8 | `tool_result` | edit_file tc_0_0 — result: ok; modified log.py 2f02d7e80400→04974a019433 |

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
Interrupted task task-64c608aae2ef (run run-739e71eaf816, session w5-780c63e5fe) — goal: add g() to log.py
  stopped after iteration 1 at event seq 8 (no checkpoint was written; the whole log was replayed)
  completed steps (1):
    - edit_file log.py — result recorded, changed since: log.py
  pending actions (0):
  remaining budget: model calls 1/12, tool calls 1/60, time 12/900.0 s — what the interrupted attempt used is not given back
  conflicts (1):
    - log.py: changed since the run last saw it (recorded 04974a019433, now 407558c0cd12, about edit_file) — the current content is kept, nothing is overwritten
  your uncommitted files, kept and not touched (3): staged.txt (staged), unstaged.txt (unstaged), untracked.txt (untracked)
[run] failed — missing: 要求修改代码，但没有任何有效变更 (要求修改代码，但运行结束时没有任何有效变更。)
usage: 0 model calls, 1 tool call, tokens unknown
```

## 恢复后新增的事件

| seq | 事件 | 内容 |
|---:|---|---|
| 9 | `run_finished` | failed / interrupted; changed log.py |
| 10 | `run_started` | run run-ecb47a23d57c, continues run-739e71eaf816 |
| 11 | `run_finished` | failed / requirement_unmet; changed  |

## 恢复后这一次尝试的结果

```json
{
 "run_id": "run-ecb47a23d57c",
 "status": "failed",
 "finish_reason": "requirement_unmet",
 "reason": "要求修改代码，但运行结束时没有任何有效变更。",
 "changed_files": {},
 "unresolved_changes": 0,
 "resumed_from": "run-739e71eaf816",
 "budget_used": {
  "model_calls": 1,
  "tool_calls": 1,
  "repairs": 0,
  "seconds": 0.016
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
