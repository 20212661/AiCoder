# W2 状态决策表

由 `evaluate_completion` 对固定的 `RunView` 快照求值生成（`w2_evidence.py`），与 `aicoder/tests/test_completion.py::test_decision_table` 同一组输入。

| 场景 | status | finish_reason | 说明 | 给模型的消息 |
|---|---|---|---|---|
| 只读问答已回答 | `succeeded` | `answered` | 模型已作答，本任务不要求修改文件。 | 无，运行结束 |
| 明确要求改代码却没有有效修改（还可继续） | `running` | `continue_make_change` | 任务要求修改代码，但至今没有任何有效变更。 | 是，继续运行 |
| 明确要求改代码却没有有效修改（提醒已用完） | `failed` | `requirement_unmet` | 要求修改代码，但运行结束时没有任何有效变更。 | 无，运行结束 |
| 最终版本全部必需检查通过 | `succeeded` | `checks_passed` | 所有必需检查在最终版本上通过。 | 无，运行结束 |
| 缺失验证环境 | `unverified` | `evidence_missing` | 缺少检查证据，无法确认改动可用：syntax_check calc.py | 无，运行结束 |
| 无法确定变更范围 | `unverified` | `unknown_change_scope` | 1 条 shell 命令可能修改了文件，变更范围未知。 | 无，运行结束 |
| 必需检查失败且可修复 | `running` | `continue_repair` | 必需检查在最终版本上未通过，再给模型一次修复机会。 | 是，继续运行 |
| 必需检查失败超过修复上限 | `failed` | `checks_failed` | 必需检查连续 3 轮未通过，超过修复上限（2）。 | 无，运行结束 |
| 关键操作被拒绝 | `blocked` | `key_operation_rejected` | 用户拒绝了关键操作：write_file（User rejected）。没有可行的替代操作，运行停止。 | 无，运行结束 |
| 预算用完 | `budget_exhausted` | `loops_exhausted` | 循环预算用完（5/5 轮）时模型尚未结束。已改动文件的证据齐全，可人工复核后提交。 | 无，运行结束 |
| 用户取消 | `cancelled` | `user_cancelled` | 运行被用户取消。 | 无，运行结束 |
| 不可恢复失败 | `failed` | `runtime_error` | 运行出错，未能完成：LLM API down | 无，运行结束 |
| 文件在检查之后又被改（证据失效） | `unverified` | `evidence_stale` | 文件在最后一次检查之后又被修改，旧证据已失效，需要重验：syntax_check calc.py | 无，运行结束 |

判定顺序（自上而下，命中即止）：取消 → 致命错误 / 工具错误上限 → 预算用完 → 条件满足则成功 → 关键操作被拒 → 必需检查失败（还有修复机会则继续，否则失败）→ 要求修改但无变更（还有提醒则继续，否则失败）→ 证据失效 / 缺失 / 范围未知则 unverified。

“成功”只认证据：检查结果绑定它实际查看的文件版本（`files` 为 路径 → sha256）；没运行的检查不算通过；shell 命令可能改了任何文件，范围未知时不报成功；要求修改却没改，无论怎么结束都不是成功。
