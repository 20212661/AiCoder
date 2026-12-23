# W1 基线（H01）

- 记录日期：2026-12-17
- HEAD：0817b128a8c03dbf049466ee78557c035c12a256（分支 main）
- 工作区：进入 W1 前已有未提交改动，原样保留，不混入本轮（见下方 diff --stat）
- Python：Python 3.12.10（新建独立环境 .venv，gitignore 已忽略；本机旧 venv 指向不存在的解释器，未使用）
- Node：v26.12.1
- 测试命令：`.venv/Scripts/python.exe -m pytest -q aicoder/tests -p no:cacheprovider`
- 结果：**1798 passed, 0 failed**, 36 warnings, 207.41s → 无既有失败（完整输出见 baseline_pytest_before_changes.txt）

## 进入 W1 时的未提交改动（git diff --stat）

~~~
 CHANGELOG.md                                 | 107 ++++++++++++
 aicoder-tui/src/hooks/useBackend.ts          |  11 ++
 aicoder-tui/src/rpc/protocol.ts              |   5 +
 aicoder-tui/src/stores/approvalStore.ts      |  13 ++
 aicoder-tui/tests/approvalStore.test.ts      |  22 +++
 aicoder/approval.py                          | 108 +++++-------
 aicoder/coders/base_coder.py                 |  26 ++-
 aicoder/graph/nodes.py                       |   9 +-
 aicoder/permission_modes.py                  | 126 +++++---------
 aicoder/repo.py                              |   5 +
 aicoder/rpc_io.py                            | 106 +++++++++++-
 aicoder/tests/conftest.py                    |   8 +-
 aicoder/tests/test_approval.py               |   2 -
 aicoder/tests/test_graph_act.py              |  16 +-
 aicoder/tests/test_graph_permissions.py      |   6 +-
 aicoder/tests/test_project_instructions.py   |   6 +
 aicoder/tests/test_symbol_index.py           |  10 +-
 aicoder/tools/executor.py                    |  42 +++--
 aicoder/tools/handlers/edit_file_handler.py  |  31 +++-
 aicoder/tools/handlers/read_file_handler.py  |  35 ++--
 aicoder/tools/handlers/run_shell_handler.py  | 248 +++++++++++++--------------
 aicoder/tools/handlers/write_file_handler.py |  28 +--
 aicoder/tools/tools/run_shell.py             |   8 +-
 23 files changed, 625 insertions(+), 353 deletions(-)
~~~

## 未跟踪文件

~~~
?? aicoder/coders/touched_files.py
?? aicoder/permission_service.py
?? aicoder/security/
?? aicoder/shell_policy.py
?? aicoder/tests/security/
?? aicoder/tests/test_harness_e2e.py
?? aicoder/tests/test_p0_security_hardening.py
?? aicoder/tests/test_permission_unification.py
?? aicoder/tests/test_security_boundary.py
?? aicoder/tools/path_guard.py
?? benchmark_report.json
?? docs/harness-roadmap.md
?? docs/stages/
?? start-tui.bat
~~~
