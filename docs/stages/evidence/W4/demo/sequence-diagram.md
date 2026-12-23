# 时序图：脚本②（检查失败 → 修复提示 → 仍失败）

由 `w4_evidence.py` 按后端实际发出的通知顺序生成（`aicoder-tui/tests/fixtures/w4-run-failed.jsonl`）。

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户 / TUI
    participant B as 后端 JsonRpcIO
    participant R as 运行时（图）
    participant M as 模型（脚本）
    participant V as 验证器
    B->>R: run_turn
    R->>B: run_started
    B->>U: run/started（run_id、预算）
    R->>B: thinking
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    M-->>R: model：call: in 78 / out 26 tokens
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    M-->>R: tool：write_file calc.py …
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    M-->>R: tool：write_file ✓ Tool 'write_file' succeeded.
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    V-->>R: verifying：lint: not_authorized
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    V-->>R: verifying：1 check(s) started
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    V-->>R: syntax_check failed
    B->>U: verification/result
    V-->>R: lint skipped
    B->>U: verification/result
    R->>B: recovery：retry — Retryable error 'verification_failed'. Attempt 1/3, 
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    V-->>R: verifying：0 passed, 1 failed
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    R->>B: recovery：continue (has_retry_or_fallback)
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    R->>B: recovery：continue (all_retry_or_fallback)
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    R->>B: thinking
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    M-->>R: model：call: in 149 / out 1 tokens
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    R->>B: thinking
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    M-->>R: model：call: in 231 / out 1 tokens
    B->>U: run/progress（seq、计数、改动、检查、用量、预算）
    R->>B: run_finished：failed / checks_failed
    B->>U: run/finished（终态，恰好一次）
```
