# W8 证据索引

对应 [W8.md](../../W8.md) 的验收记录。所有文件已脱敏：仓库 `<repo>`，干净目录 `<clean>`，临时目录 `<tmp>`，解释器 `<python>`，开发虚拟环境 `<venv>`，用户目录 `<home>`，系统 Python 目录 `<sys-python>`，账户名 `<user>`，主机名 `<host>`，JDK `<jdk>`，Maven `<maven>`，Node 目录 `<node-dir>`。演示产物是演示脚本自己脱敏的，在那些文件里 `<repo>` 指的是干净目录里那份副本。

这一阶段的三句话：

- **五条用例都是在一个仓库外的干净目录里验的**：工作区导出（已跟踪加未跟踪、不含任何被忽略的文件），用系统解释器新建虚拟环境安装，每一项检查都用这个环境跑；验证时机器上没有 `~/.aicoder/settings.json`，环境里没有任何 `*_API_KEY`。
- **三段演示各从干净样例连续复跑两轮，每一条核对都成立**；外加一个配录屏的负面案例。全部是脚本模型。
- **两次快照。** 后端全量、TUI、评测、演示跑在第一次导出的快照上（树 `f1fa2e6c…`）；之后只改了文档和两个 Java 测试文件，Java、无密钥检查、扫描和简历证据核对跑在最终的快照上（树 `f7b23c3d…`）。见下文。

## 文件

| 文件 | 内容 |
|---|---|
| [w8_evidence.py](w8_evidence.py) | 证据脚本：导出工作区、记录快照、新建虚拟环境安装、逐项运行发布检查、演示两轮、脱敏扫描、逐条判定五个用例 |
| [snapshot.json](snapshot.json) | 最终快照：786 个文件、清单摘要、Git 树对象号、HEAD；`snapshot-run-1.json` 是第一次导出的快照 |
| [snapshot-files.txt](snapshot-files.txt) | 快照里有哪些文件（“发布内容”就是这份清单，扫描按它来） |
| [environment.json](environment.json) | 操作系统、解释器、pip、关键依赖的版本、Node / TypeScript / JDK / Maven / Git、Maven Wrapper 的发行版、环境里有没有密钥、有没有用户配置文件 |
| [pip-freeze.txt](pip-freeze.txt) | 干净目录里新建的环境解析到的全部依赖版本 |
| [steps/](steps/) | 每一项检查的命令、退出码、耗时（`*.json`）和完整输出（`*.txt`），以及每一步的结构化结果（`*.result.json`） |
| [java-tests.json](java-tests.json) | `aicoder-server` 的测试逐个类的结果 |
| [cases/](cases/) | 五个用例的判定：每条通过条件的实际读数 |
| [demos/all/](demos/all/)、[demos/negative/](demos/negative/) | 三段演示各两轮、负面案例一轮：每轮的 `report.json`、事件流、日志、时间线、最终 diff、外部判定器的输出 |

`steps/` 里按名字找：

| 名字 | 内容 |
|---|---|
| `install-venv`、`install-pip`、`install-pip-check`、`install-npm-ci` | 新建虚拟环境、`pip install -e ".[dev]"`、`pip check`、`npm ci` |
| `backend-pytest` | 后端全量，`AICODER_REAL_TOOLS=1` |
| `tui-typecheck`、`tui-test`、`tui-build` | TUI 三项 |
| `java-mvn-test` | Java 任务服务；`java-mvn-test.run-1.txt`、`.run-2.txt` 是之前两次没通过的输出，原因见下文 |
| `benchmark-selftest`、`benchmark-reference`、`benchmark-claim` | 评测的三条无密钥命令 |
| `demos-all`、`demos-negative` | 演示 |
| `nokey-exec` | 没有密钥时的真实模型路径：退出码 2，什么都没跑 |

## 通过条件

| 用例 | 通过条件 | 结果 |
|---|---|---|
| W8-1 | 干净目录里按 README 安装成功；新建的虚拟环境；演示不需要密钥；没有用户配置文件；没有密钥时真实模型路径明确说明、什么都没跑；给出已测操作系统 | 通过（7 项读数见 [cases/W8-1.json](cases/W8-1.json)） |
| W8-2 | 后端全量通过且无跳过；TUI 三项通过；Java 测试通过；评测三条命令通过 | 通过 |
| W8-3 | 三段各两轮，每轮每条核对成立；冲突演示以保护用户修改为成功 | 通过：7 次运行、66 条核对全部成立 |
| W8-4 | 发布内容和证据里没有私有路径、密钥、日志或会话文件；简历证据表引用的 155 处代码和测试都存在；没有提升数字 | 通过 |
| W8-5 | 负面案例的四个部分齐全；可以离线复现 | 通过 |

## 几个值得看的读数

- **后端全量：2276 passed、0 skipped，42 分 28 秒。** 开发机的热缓存下是 16～19 分钟；这是全新安装的冷环境第一次运行，而且前几分钟机器上同时在跑一个 TUI 窗口和一次真实模型调用。比 W7 结束时多的 11 个用例是本阶段新增的（两个修复各一个、演示的守卫测试九个）。
- **Java：37 个，第一次没过。** 第一次（[run-1](steps/java-mvn-test.run-1.txt)）`ServiceRestartTest` 在清理阶段删除日志文件失败——Windows 上句柄比进程晚释放一会儿；第二次（[run-2](steps/java-mvn-test.run-2.txt)）`RealWorkerTest` 里两个用例等 Worker 进入暂停超时——等待上限 10 秒是按热缓存下的启动时间定的，冷环境里 Python 子进程要 8～10 秒。两处都是测试的稳健性问题，没有改服务代码：清理加了重试，等待上限放到 30 秒（条件满足即返回）。第三次（最终快照，仍是冷缓存）37 个全部通过，173 秒。
- **评测复测**（[benchmark-*.txt](steps/)）：判定器自测 32 题、46 个坏样本全部如预期；参考解 32/32 通过、误报完成 0/31、修复成功 3/3；自称完成 0/32 通过、没有一次自报成功。与 W6 的数字相同，仍然不是模型结果。
- **演示 2**：失败那一版 `OrderService.java` 的摘要 `db52245788d4` 与首版补丁一致，通过那一版 `06dbc3d1d192` 与参考解一致；事件流里 `verification_result(failed)` 在第 33 条、`recovery_decision` 在第 34 条、修复的那次 `model_call` 在第 40 条。
- **演示 3**：进程 1 退出码 137、8 条事件、没有终态；接续之后 `notes.txt` 逐字节是用户的内容，`git status` 前后都是 ` M notes.txt` 和 `?? todo.md`。
- **扫描**：发布内容 786 个文件加证据文件，共 856 个，没有命中。`aicoder/tests/test_rpc_e2e.py` 里有一个 `sk-test-e2e-fake-key`，是测试用的占位串，扫描按“自称 fake / test / example 的不算”放过。

## 两次快照

| | 第一次导出 | 最终 |
|---|---|---|
| 时间 | 13:08 | 14:57 |
| Git 树 | `f1fa2e6c6c73aebb5ba1b1d9f0da1b77c4c5215e` | `feaa69eb50946305a667ac87558b3130b2f0c722` |
| 在它上面跑的 | 安装、后端全量、TUI、评测、演示 | Java、无密钥检查、扫描、简历证据核对 |

Java 和无密钥检查实际跑在中间的一次导出上（14:48，树 `f7b23c3dbe8c…`）；它与最终快照之间只差三份文档（roadmap、`demos/README.md`、`W8.md`），这两项检查不读它们。扫描和简历证据核对跑在最终快照上。

第一次导出与最终快照之间差九个文件：`README.md`、`CHANGELOG.md`、`docs/resume-evidence.md`、`docs/evaluation.md`、`docs/harness-roadmap.md`、`demos/README.md`、`docs/stages/W8.md`（回填的文档），以及 `aicoder-server/src/test/java/com/aicoder/server/engine/ServiceRestartTest.java`、`aicoder-server/src/test/java/com/aicoder/server/support/ServiceTest.java`（上面说的两处测试修正）。Python 代码、TUI 代码、演示脚本、题库在这期间没有动过，所以第一次快照上的后端、TUI、评测和演示结果对最终快照同样成立。

Git 树是用临时索引对工作区算出来的（不碰真正的索引和任何引用），不包含本证据目录。把验证时的工作区内容原样提交之后，`git rev-parse HEAD^{tree}` 会因为多出这个证据目录和 `W8.md` 的回填而不同，所以更实际的核对办法是：提交之后用 [snapshot-files.txt](snapshot-files.txt) 对照 `git ls-files`，逐个文件确认内容一致。

## 验证之后的改动

**同一天晚上，第一次在 TUI 里用真实模型，暴露了四个问题并已修**（`docs/stages/W8.md` 的“本轮决定与遗留”里有完整说明，CHANGELOG 的 Fixed 和 Changed 里有条目）：后端起的子进程继承后端的标准输入会挂住（13 处调用改为 `stdin=DEVNULL`，`aicoder/tests/test_child_stdin.py`）；系统提示里被当成对话历史的示例对话（去掉）；act 模式把闲聊当成改代码任务（判定器新增“模型说明不需要改动”的出路，只对有人盯着的运行生效，`aicoder/tests/test_completion.py` 新增 8 个用例）；审批提示写明命令（`aicoder/tests/test_graph_permissions.py` 新增 2 个用例）。这些改动落在 Python 代码里，**上文的快照和后端全量输出对应的是改动之前的代码**；改动之后的全量回归输出归档在 `steps/backend-after-tui-fixes.txt`。

验收通过之后（同一天），`aicoder-tui/src/official-ink/` 下的组件按 Claude Code 的排版习惯改了外观（只改显示，`docs/stages/W8.md` 的“本轮决定与遗留”里有说明）：`theme.ts`、`ChatView.tsx`、`ToolCallCard.tsx`、`MessageBlock.tsx`、`Markdown.tsx`、`PlanBlock.tsx`、`PlanPanel.tsx`、`RunPanel.tsx`、`ApprovalPanel.tsx`、`StatusBar.tsx`、`InputBox.tsx` 的渲染部分、两个选择器、`App.tsx` 的启动画面；新增 `aicoder-tui/scripts/snapshot-tui.tsx` 和 `aicoder-tui/tests/layout.test.tsx`。随后又修了 TUI 在运行结束后卡在 streaming 的问题（通知处理抽成 `aicoder-tui/src/hooks/notifications.ts`，`tests/notifications.test.ts`）。所以本目录里 `tui-typecheck`、`tui-test`、`tui-build` 三份输出对应的是改版之前的代码；改版之后这三项在开发环境重跑，输出归档在 `steps/tui-restyle-typecheck.txt`、`tui-restyle-test.txt`、`tui-restyle-build.txt`，最终一次在 `steps/tui-after-fixes-*.txt`。后端、Java 和演示的代码在改版时没有动。上文的 Git 树和文件清单是改版之前的。

2026-12-23～24 又做了 TUI 外观改版的第二步（欢迎框、转轮行、红绿改动、三行结果、`shift+tab`、输入框贴底；`docs/stages/W8.md` 的“本轮决定与遗留”里有说明），并把判定器提醒的措辞改成“单独一行、别无其他”（`aicoder/harness/completion.py` 的提示文本）。之后在开发环境重跑：后端全量（含真实工具链）2291 passed、0 skipped（`steps/backend-after-tui-restyle2.txt`），TUI 107 个测试和 typecheck、build（`steps/tui-after-restyle2-*.txt`），Java 38 个（`steps/java-after-tui-restyle2.txt`）。后端全量跑完之后又只改了 TUI（写给判定器提醒的那条回复在流式输出后又被显示出来，已修）；后端里有一条例子会对真实的 `aicoder-tui` 跑 `tsc`（`test_project_verification.py`，需要真实工具链），这一条对最终的 TUI 源码重跑通过，输出在 `steps/project-verification-after-tui-fix.txt`。预览图 `docs/images/tui-*.png` 是静态渲染，不是终端截图。

**更正（2026-12-24）：Java 输出的脱敏。** Maven 的输出在这台机器上是 GBK 编码。`steps/java-after-tui-fixes.txt` 归档时按 UTF-8 解码，仓库路径里的中文成了替换字符，脱敏没有匹配上，文件里留下了仓库的私有路径（`docs/stages/evidence/W7/java_tests_output.txt` 也是这样，W7 归档时的原因相同）。现在两份 W8 的文件从原始输出重新解码、脱敏（`<repo>`、`<python>`），W7 的那份把乱码形式的路径替换成 `<repo>`；`Tests run`、`BUILD SUCCESS` 这些结果行前后一致，测试输出没有别的改动。更正之后扫描 `docs/`、`demos/`、README、CHANGELOG 里的私有路径、账户名和密钥：0 处。

**2026-12-24：推送之后的第一次 CI。** 四条提交推到 GitHub 之后，CI 在 Ubuntu 上跑后端全量：9 个失败、2272 通过（`steps/ci-first-run-after-push.txt`）。都是测试和实现只在 Windows 上写、从未在 Linux 上运行留下的，逐个在 Ubuntu 里复现并修掉（`docs/stages/W8.md` 的“本轮决定与遗留”和 CHANGELOG 的 Fixed 里有说明）。修后重跑后端全量：Ubuntu 24.04 **2285 passed、0 failed、10 skipped**（`steps/backend-ubuntu-after-ci-fix.txt`；WSL 里的一份仓库副本，`AICODER_REAL_TOOLS` 未设，和 CI 一样，机器上没有 ripgrep），Windows 11 **2298 passed、0 skipped**（`steps/backend-windows-after-ci-fix.txt`；含真实工具链）。推送修复之后 CI 四个任务全部通过（`backend` 2285 passed、10 skipped），记录在 `steps/ci-second-run-after-fixes.txt`。**上文“只在 Windows 11 上验证过”从这一轮起只对一部分成立**：后端在 Linux 上也验证过了，CI 在 GitHub 的 Ubuntu 上运行；TUI 界面、Java 任务服务和演示仍只在 Windows 上运行过。

## 复现

在仓库根目录、已安装开发依赖的 `.venv` 下（全程不需要密钥；脚本给子进程设的 `AICODER_CONFIG` 指向一个不存在的文件，机器上有没有密钥都不影响）：

~~~powershell
.venv\Scripts\python.exe docs\stages\evidence\W8\w8_evidence.py --fresh-venv     # 全部，约 55 分钟
.venv\Scripts\python.exe docs\stages\evidence\W8\w8_evidence.py --only cases      # 只按已记录的结果重新判定
python demos\run_demo.py all --rounds 2
~~~
