# W3 基线

- 记录日期：2026-12-17
- 提交：`0817b128a8c03dbf049466ee78557c035c12a256`（分支 main）加未提交改动（进入 W1 前的改动、W1 与 W2 的改动）
- 环境：Windows 10.0.26300 x64 · Python 3.12.10（`.venv`）· Node v26.12.1 · Temurin 21.0.13.1（`JAVA_HOME` 已设）· 本机 Maven 3.9.16 · `~/.m2` 配了阿里云镜像，本地仓库已有 Spring Boot 3.5.16
- 进入条件：W2 的终态稳定（见 [W2 证据](../W2/README.md)）；JDK、Maven、Node 都在，Maven Wrapper 发型版首次运行时下载（22 秒，含下载），之后每次 `mvn test` 约 4～7 秒
- 起点回归：改动前全量 **1983 passed**（`baseline_pytest_before_changes.txt`）

## W3 之前的现状

这一节来自改动前对代码的阅读，不是探针实测；W2 的基线有探针，这一轮没有先写探针就动手了，是顺序上的欠缺。

1. **检查不认项目。** `plan_verification_tasks` 把所有改动文件当成工作区根的一个项目：`cwd` 一律是根，TypeScript 只在根目录有 `tsconfig.json` 时才检查。本仓库的 TUI 在 `aicoder-tui/` 下，改它的 `.tsx` 什么检查都不会触发（触发扩展名只有 `.py`、`.js`、`.ts`）。
2. **必需检查默认只有 `syntax_check`。** 改 `.tsx` 或 `.java` 可以在零证据的情况下 `succeeded`。
3. **失败信息没有可用内容。** runner 只保留输出的前 500 个字符，反馈给模型时再截到 400。pytest 还带着 `-x`，只报第一个失败。Maven 这种输出很长的工具，真正的失败原因在截断之后，模型看不到测试名和位置。
4. **修复预算互相牵制。** `max_nudges=1` 同时管住所有判定提醒，必需检查失败最多提醒一次；没有“同一失败且无进展”的早停。
5. **不区分失败来源。** 没有基线，分不清“运行前就失败”和“本次改坏”；缺 JDK、依赖解析不了这类环境问题，要么被当成检查失败，要么原因码笼统。
6. **没有 Java / Maven 的任何支持。**

`policy.py` 里还有从 W1 起就没有被调用的 `should_suppress_verification`，以及与 planner 不一致的任务级别（`test_subset` 在 policy 里是 strict，在 planner 里是 standard）。
