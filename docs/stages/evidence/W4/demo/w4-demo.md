# W4 首版演示（90 秒）

三个脚本各跑一次真实运行时（只替换模型）。面板内容由 TUI 的真实 `runStore` / `runView` 计算
（`aicoder-tui/scripts/replay-run.ts` 回放后端实际发出的通知）；外框和节奏是示意。
每帧之间的间隔是为阅读放慢的——真实运行时每个脚本约 1 秒跑完。

## ① 修改后必需检查通过（成功）

任务：`fix calc.py`

### run/started (seq 1)

```
▸ run run-fc753b6bc6… · thinking
  budget: model 0/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
```

### run/progress (seq 3)

```
▸ run run-fc753b6bc6… · thinking
  budget: model 1/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
```

### run/progress (seq 4)

```
▸ run run-fc753b6bc6… · model — call: in 77 / out 28 tokens
  budget: model 1/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 0 tool calls, ~77 in / ~28 out (estimated)
```

### run/progress (seq 5)

```
▸ run run-fc753b6bc6… · tool — edit_file calc.py …
  budget: model 1/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 0 tool calls, ~77 in / ~28 out (estimated)
```

### run/progress (seq 7)

```
▸ run run-fc753b6bc6… · tool — edit_file ✓ Tool 'edit_file' succeeded.
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 8)

```
▸ run run-fc753b6bc6… · verifying — lint: not_authorized
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 9)

```
▸ run run-fc753b6bc6… · verifying — 1 check(s) started
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### verification/result (seq 10)

```
▸ run run-fc753b6bc6… · verifying — syntax_check passed
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### verification/result (seq 11)

```
▸ run run-fc753b6bc6… · verifying — lint skipped
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 12)

```
▸ run run-fc753b6bc6… · verifying — 1 passed, 0 failed
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 13)

```
▸ run run-fc753b6bc6… · recovery — continue (all_passed)
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 14)

```
▸ run run-fc753b6bc6… · recovery — continue (no_recovery_decisions)
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 16)

```
▸ run run-fc753b6bc6… · thinking
  budget: model 2/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~77 in / ~28 out (estimated)
```

### run/progress (seq 17)

```
▸ run run-fc753b6bc6… · model — call: in 88 / out 1 tokens
  budget: model 2/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✓ syntax_check · - lint (not_authorized)
  usage: 2 model calls, 1 tool call, ~165 in / ~29 out (estimated)
```

### run/finished (seq 19)

```
■ succeeded (checks_passed) — 所有必需检查在最终版本上通过。
  1 file changed: calc.py
  checks: ✓ syntax_check
  budget: model 2/12 · tools 1/60 · time 0:00/15:00
  usage: 2 model calls, 1 tool call, ~165 in / ~29 out (estimated)
```

## ② 检查失败 → 提示修复 → 仍失败（失败）

任务：`break calc.py`

### run/started (seq 1)

```
▸ run run-4685eeb02a… · thinking
  budget: model 0/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
```

### run/progress (seq 3)

```
▸ run run-4685eeb02a… · thinking
  budget: model 1/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
```

### run/progress (seq 4)

```
▸ run run-4685eeb02a… · model — call: in 78 / out 26 tokens
  budget: model 1/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 0 tool calls, ~78 in / ~26 out (estimated)
```

### run/progress (seq 5)

```
▸ run run-4685eeb02a… · tool — write_file calc.py …
  budget: model 1/12 · tools 0/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 0 tool calls, ~78 in / ~26 out (estimated)
```

### run/progress (seq 7)

```
▸ run run-4685eeb02a… · tool — write_file ✓ Tool 'write_file' succeeded.
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 8)

```
▸ run run-4685eeb02a… · verifying — lint: not_authorized
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 9)

```
▸ run run-4685eeb02a… · verifying — 1 check(s) started
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### verification/result (seq 10)

```
▸ run run-4685eeb02a… · verifying — syntax_check failed
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### verification/result (seq 11)

```
▸ run run-4685eeb02a… · verifying — lint skipped
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 12)

```
▸ run run-4685eeb02a… · recovery — retry — Retryable error 'verification_failed'. Attempt 1/3, 3 remaining.
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 13)

```
▸ run run-4685eeb02a… · verifying — 0 passed, 1 failed
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 14)

```
▸ run run-4685eeb02a… · recovery — continue (has_retry_or_fallback)
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 15)

```
▸ run run-4685eeb02a… · recovery — continue (all_retry_or_fallback)
  budget: model 1/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 17)

```
▸ run run-4685eeb02a… · thinking
  budget: model 2/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 1 model call, 1 tool call, ~78 in / ~26 out (estimated)
```

### run/progress (seq 18)

```
▸ run run-4685eeb02a… · model — call: in 149 / out 1 tokens
  budget: model 2/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 2 model calls, 1 tool call, ~227 in / ~27 out (estimated)
```

### run/progress (seq 21)

```
▸ run run-4685eeb02a… · thinking
  budget: model 3/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 2 model calls, 1 tool call, ~227 in / ~27 out (estimated)
```

### run/progress (seq 22)

```
▸ run run-4685eeb02a… · model — call: in 231 / out 1 tokens
  budget: model 3/12 · tools 1/60 · time 0:00/15:00
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed) · - lint (not_authorized)
  usage: 3 model calls, 1 tool call, ~458 in / ~28 out (estimated)
```

### run/finished (seq 24)

```
■ failed (checks_failed) — 必需检查再次失败，且上次提醒后工作区没有变化（同一错误、没有进展），停止重试：syntax error
  1 file changed: calc.py
  checks: ✗ syntax_check (1 failed)
  unmet: 必需检查未通过：syntax_check calc.py
  budget: model 3/12 · tools 1/60 · time 0:00/15:00
  usage: 3 model calls, 1 tool call, ~458 in / ~28 out (estimated)
```

## ③ 模型调用上限设为 2，第三次仍要调用（预算耗尽）

任务：`read every file`

### run/started (seq 1)

```
▸ run run-0fc5bb8f4a… · thinking
  budget: model 0/2 · tools 0/60 · time 0:00/15:00
  no files changed yet
```

### run/progress (seq 3)

```
▸ run run-0fc5bb8f4a… · thinking
  budget: model 1/2 · tools 0/60 · time 0:00/15:00
  no files changed yet
```

### run/progress (seq 4)

```
▸ run run-0fc5bb8f4a… · model — call: in 109 / out 13 tokens
  budget: model 1/2 · tools 0/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 0 tool calls, ~109 in / ~13 out (estimated)
```

### run/progress (seq 5)

```
▸ run run-0fc5bb8f4a… · tool — read_file f0.txt …
  budget: model 1/2 · tools 0/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 0 tool calls, ~109 in / ~13 out (estimated)
```

### run/progress (seq 7)

```
▸ run run-0fc5bb8f4a… · tool — read_file ✓ Tool 'read_file' succeeded.
  budget: model 1/2 · tools 1/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 1 tool call, ~109 in / ~13 out (estimated)
```

### run/progress (seq 8)

```
▸ run run-0fc5bb8f4a… · recovery — continue (no_recovery_decisions)
  budget: model 1/2 · tools 1/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 1 tool call, ~109 in / ~13 out (estimated)
```

### run/progress (seq 10)

```
▸ run run-0fc5bb8f4a… · thinking
  budget: model 2/2 · tools 1/60 · time 0:00/15:00
  no files changed yet
  usage: 1 model call, 1 tool call, ~109 in / ~13 out (estimated)
```

### run/progress (seq 11)

```
▸ run run-0fc5bb8f4a… · model — call: in 125 / out 13 tokens
  budget: model 2/2 · tools 1/60 · time 0:00/15:00
  no files changed yet
  usage: 2 model calls, 1 tool call, ~234 in / ~26 out (estimated)
```

### run/progress (seq 12)

```
▸ run run-0fc5bb8f4a… · tool — read_file f1.txt …
  budget: model 2/2 · tools 1/60 · time 0:00/15:00
  no files changed yet
  usage: 2 model calls, 1 tool call, ~234 in / ~26 out (estimated)
```

### run/progress (seq 14)

```
▸ run run-0fc5bb8f4a… · tool — read_file ✓ Tool 'read_file' succeeded.
  budget: model 2/2 · tools 2/60 · time 0:00/15:00
  no files changed yet
  usage: 2 model calls, 2 tool calls, ~234 in / ~26 out (estimated)
```

### run/progress (seq 15)

```
▸ run run-0fc5bb8f4a… · recovery — continue (no_recovery_decisions)
  budget: model 2/2 · tools 2/60 · time 0:00/15:00
  no files changed yet
  usage: 2 model calls, 2 tool calls, ~234 in / ~26 out (estimated)
```

### run/progress (seq 16)

```
▸ run run-0fc5bb8f4a… · budget — model_calls used up —
  budget: model 2/2 · tools 2/60 · time 0:00/15:00 · stopped by model-call budget
  no files changed yet
  usage: 2 model calls, 2 tool calls, ~234 in / ~26 out (estimated)
```

### run/finished (seq 17)

```
■ budget_exhausted (loops_exhausted) — 循环预算用完（2/2 轮）时模型尚未结束。任务未完成。
  no files changed
  unmet: 要求修改代码，但没有任何有效变更
  budget: model 2/2 · tools 2/60 · time 0:00/15:00 · stopped by model-call budget
  usage: 2 model calls, 2 tool calls, ~234 in / ~26 out (estimated)
```

