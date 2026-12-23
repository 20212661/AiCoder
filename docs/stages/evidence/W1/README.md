# W1 证据索引

对应 [W1.md](../../W1.md) 的验收记录。所有文件已脱敏：工作区显示为 `<root>`，解释器为 `<python>`，临时目录为 `<tmp>`，用户目录为 `<home>`，账户名为 `<user>`。

## 文件

| 文件 | 内容 |
|---|---|
| [baseline.md](baseline.md) | 进入 W1 时的提交、未提交差异、Python/Node 版本、测试命令 |
| [baseline_pytest_before_changes.txt](baseline_pytest_before_changes.txt) | 改动前的全量测试：1798 passed，无既有失败 |
| [harness_e2e_before_fix.txt](harness_e2e_before_fix.txt) | 新增的 test_harness_e2e.py 在**未修复**代码上的输出：8 failed / 1 passed |
| [harness_e2e_after_fix.txt](harness_e2e_after_fix.txt) | 同一组用例在修复后的输出：9 passed |
| [full_pytest_after_changes.txt](full_pytest_after_changes.txt) | 修复后的全量测试 |
| [tui_checks.txt](tui_checks.txt) | TUI typecheck / test / build（W1 未改 TUI，按合并前检查清单执行） |
| `cases/*.json` | 每个验收用例的脱敏证据：文件 sha256、变更台账、子进程调用（argv、shell、cwd）、verification 事件、工具事件 |

## 修复前后对照（读法）

| 现象 | 修复前 | 修复后 |
|---|---|---|
| 写入坏语法的 `bad.py` | `subprocess calls=[]`，无 `verification_result` | `py_compile` 退出码 1，事件含路径、sha256、`SyntaxError` |
| 只做符号查找 | 起了 2 个进程（`py_compile`、`flake8`，`shell: true`） | 0 个进程、0 个验证事件 |
| 同内容重写 | 记为 modified | 记为 unchanged，不进台账 |
| 台账路径 | 绝对路径 | 工作区相对路径 |
| 验证命令 | 拼接字符串 + `shell=True` | argv + cwd，`shell: false` |

`cases/` 中 `verification_result` 的 `files` 字段是「路径 → sha256」，即这次检查实际看的文件版本；`reused: true` 表示同一 (检查, 文件版本) 已有结果、未重跑。

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下：

~~~powershell
.venv\Scripts\python.exe -m pytest -q aicoder\tests -p no:cacheprovider
$env:AICODER_W1_EVIDENCE_DIR = "docs/stages/evidence/W1/cases"
.venv\Scripts\python.exe -m pytest -q aicoder\tests\test_harness_e2e.py -p no:cacheprovider
npm --prefix aicoder-tui run typecheck
npm --prefix aicoder-tui test
npm --prefix aicoder-tui run build
~~~

`harness_e2e_before_fix.txt` 是历史记录，只能在 W1 之前的代码上复现（提交 0817b12 加当时的未提交改动）。
