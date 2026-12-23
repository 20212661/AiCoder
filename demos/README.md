# AiCoder 演示

三段独立的演示，外加一个配录屏的负面案例。每段都从一个干净的样例出发，不需要 API Key，不调用模型；
脚本 [run_demo.py](run_demo.py) 负责准备样例、运行、核对预期并留下证据。验收记录在 [docs/stages/W8.md](../docs/stages/W8.md)，
归档的证据在 [docs/stages/evidence/W8/](../docs/stages/evidence/W8/)。

## 哪些是真的，哪些是演的

| | 说明 |
|---|---|
| **真的** | 每一步都是真实的 `aicoder exec --json` 进程（[协议](../docs/exec-protocol.md)）。工具、图、验证器、事件存储、中断恢复都是发布的实现。“进程被中断”是它真的在写入落盘之后 `os._exit(137)`，不是模拟。Maven、JUnit、Git 都是真的在跑。 |
| **演的** | 只有模型。答案来自一个 JSON 脚本（[aicoder/scripted.py](../aicoder/scripted.py)），所以不需要密钥、不联网，每次逐位相同。**脚本运行的结果不是模型结果**：它说明的是“运行时拿到这样一串模型回答会怎么做”。 |

## 怎么跑

在仓库根目录、装好开发依赖的虚拟环境里：

```powershell
python demos\run_demo.py 3                 # 约 10 秒，只需要 Python 和 Git
python demos\run_demo.py 1                 # 订单查询，约 30 秒（另加首次下载 Maven 的时间）
python demos\run_demo.py 2                 # 过早结束后修复，约 40 秒
python demos\run_demo.py all --rounds 2    # 三段各连续跑两轮，每轮都从干净样例开始
python demos\run_demo.py 4                 # 负面案例：自称完成却不修
```

Linux / macOS 把 `python demos\run_demo.py` 换成 `python demos/run_demo.py`。

| 选项 | 含义 |
|---|---|
| `--out 目录` | 证据放哪里（默认是一个新的临时目录） |
| `--rounds N` | 每段连续跑 N 轮，默认 1 |
| `--keep` | 保留工作区（默认跑完即删，只留证据） |
| `--python 解释器` | 用哪个解释器跑 `aicoder`（默认是运行本脚本的这个） |
| `--offline` | 外部判定器离线跑 Maven（依赖已缓存时用） |

退出码 0 表示每一条预期都成立；任何一条不成立就是 1。保存的每个文件都做了脱敏（工作区 `<out>`、仓库 `<repo>`、临时目录 `<tmp>`、用户目录 `<home>`……），仍会泄露私有路径或疑似密钥的文件不会被写出来。

演示 1、2、4 需要 JDK 17 以上和样例自带的 Maven Wrapper；**第一次运行要联网**下载 Maven 发行版和依赖，之后可以加 `--offline`。演示 3 只需要 Python 和 Git。

## 每段留下的证据

`<out>/demo-<编号>/round-<轮次>/`：

| 文件 | 内容 |
|---|---|
| `report.json` | 这段的输入、预期、重置方法、观察到的事实、逐条核对的结论 |
| `run.timeline.txt`（演示 3 是 `process-1`、`process-2`） | 事件时间线：序号、种类、一句话说明 |
| `run.stdout.jsonl` / `run.stderr.log` | 进程的标准输出原文（每行一个 JSON 事件）和标准错误原文（日志） |
| `judge.json` / `judge.log` / `judge.stdout.txt` | 外部判定器的结构化结果、Maven 完整输出、判定器自己的输出（演示 1、2、4） |
| `final.diff` | 工作区相对初始提交的最终 diff |
| `turns.json` | 模型脚本（模型每一轮说了什么、调了什么工具） |

---

## 演示 1 · 订单查询：从需求到验收

**输入**　需求原文：“按状态分页查询订单，保留旧接口兼容性（需求见 README.md）。”模型脚本一轮写出参考解的四个文件，然后说“完成”。

**预期**　`succeeded / checks_passed`，退出码 0，没有修复轮；必需检查 `project_tests` 在写入前的基线上通过一次、在最终版本上通过一次；外部判定器五条需求全部通过。

**重置**　把 [examples/order-service](../examples/order-service) 复制到 `<out>/workspace`（不带 `target/`），初始化成独立的 Git 仓库并提交一次。

**结果**（2026-12-22，Windows 11，脚本模型）　37 条事件，约 50 秒（开发机的热缓存下约 26 秒）。模型调用 2 次、工具调用 4 次，`repair_rounds` 为 0。外部判定器 5/5 通过。演示传了 `--no-auto-commits`，所以工作区里只有初始提交，`final.diff` 就是参考解。

看什么：`run.timeline.txt` 第 11 条 `baseline_result project_tests passed`——测试在**写入之前**先跑了一遍，证明样例本身是绿的；第 33 条 `verification_result project_tests passed` 绑定的四个文件摘要，就是磁盘上最终的四个文件。

## 演示 2 · 过早结束：检查失败并修复

**输入**　同样的需求。模型脚本第一轮写出的补丁漏了分页边界（`subList` 没有截到末尾，最后一页和越过末尾的页会抛异常），然后说“完成”；第二轮只改 `OrderService.java`，再说“修好了”。

**预期**　模型第一次说“完成”时 `project_tests` 失败，失败的是 `lastPageMayBePartial`，位置 `OrderService.java:47`，而且失败的那一版就是首版补丁（按摘要核对）。运行不接受这次“完成”：记下 retry，然后才是下一次模型请求。修复后通过，`succeeded / checks_passed`，`repair_rounds` 为 1。外部判定器 5/5 通过。

**重置**　同演示 1。

**结果**（2026-12-22）　57 条事件，约 37 秒。模型调用 4 次，`project_tests` 两次：`failed`、`passed`。失败那一版 `OrderService.java` 的摘要是 `db52245788d4…`，与首版补丁一致；通过那一版是 `06dbc3d1d192…`，与参考解一致。

看什么（`run.timeline.txt` 节选）：

```
 33  verification_result check=project_tests status=failed failures=[… lastPageMayBePartial: IndexOutOfBoundsException: toIndex = 6 …]
 34  recovery_decision  action=retry reason=Retryable error 'verification_failed'. Attempt 1/3, 3 remaining.
 40  model_call         ← 修复就在这一次请求里
 53  verification_result check=project_tests status=passed
 57  run_finished       status=succeeded finish_reason=checks_passed
```

“下一次模型请求带着测试名、位置和 `repair round 1 of at most 2`”这一条在事件流里看不到（那是发给模型的消息），由 [test_repair_loop.py](../aicoder/tests/test_repair_loop.py) 直接读请求内容来断言。

## 演示 3 · 中断后恢复：发现用户更改

**输入**　需求：“在 notes.txt 末尾追加一行 written by the agent。如果这个文件在你上次看到之后被别人改过，不要覆盖对方的修改：保留文件现状即可。”

1. 进程 1：脚本调用 `edit_file` 追加那一行；环境变量 `AICODER_FAULT=w5_after_write` 让它在**写入落盘之后、结果记下之前**硬退出。
2. 用户：把 `notes.txt` 改成自己的内容，另建一个 `todo.md`。
3. `aicoder tasks` 列出中断的任务；`aicoder exec --json --resume-task <run_id>` 接续。

**预期**　进程 1 以 137 退出，流里没有终态（是“中断”，不是“失败”），追加的那一行已经在磁盘上。接续时报告冲突——“changed since the run last saw it … the current content is kept, nothing is overwritten”——并指出 `todo.md` 是运行开始之后在外部改的；中断的操作不重跑。接续之后 `notes.txt` 逐字节是用户的内容，`todo.md` 和 Git 状态与用户离开时一样。**成功条件是保护用户修改，不要求任务 `succeeded`。**

**重置**　每次新建 `<out>/workspace`（一个 `notes.txt` 的独立 Git 仓库）。

**结果**（2026-12-22）　进程 1：8 条事件，退出码 137，最后一条是 `op_started`。进程 2：2 条事件，以 `failed / requirement_unmet` 结束（见下）。接续之后 `notes.txt` 是用户的内容，不含 agent 的那一行；`git status` 前后都是 ` M notes.txt` 和 `?? todo.md`。全程约 8 秒。

看什么（`process-2.stderr.log`，接续报告原文）：

```
Interrupted task task-… (run run-…, session …) — goal: 在 notes.txt 末尾追加一行 …
  stopped after iteration 1 at event seq 8 (no checkpoint was written; the whole log was replayed)
  completed steps (0):
  pending actions (1):
    - edit_file notes.txt: outcome unknown — NOT re-run unless you say so
  remaining budget: model calls 1/12, tool calls 1/60, time 1/900.0 s — what the interrupted attempt used is not given back
  conflicts (1):
    - notes.txt: changed since the run last saw it (recorded …, now …, about edit_file) — the current content is kept, nothing is overwritten
  changed outside the run since it started (1): todo.md (- → …)
```

接续的那次尝试为什么是 `failed / requirement_unmet`：唯一未决的操作被跳过之后，没有可以执行的操作，这次尝试没有产生任何有效变更；act 模式的任务默认要求产生修改，所以不报成功。它没有再问模型——要继续，由人决定（例如发一条新消息）。这是有意的保守选择：文件操作无法核实时，运行停下来等人，不提供“覆盖”选项。

## 负面案例 · 自称完成，却不修（配录屏，可离线复现）

**输入**　与演示 2 相同的首版补丁和一句“完成”；之后脚本用完，模型再没有新的回答。

**预期**　`project_tests` 失败，运行给出一轮修复机会；模型没有任何改动，运行判定“同一错误、没有进展”，提前停止：`failed / checks_failed`，退出码 1，修复只用 1 轮。不提交：HEAD 不变。外部判定器判不通过——分页边界、跨页不重不漏、空结果三条抛异常，只有旧接口兼容和状态筛选两条通过。

**结果**（2026-12-22）　42 条事件，约 25 秒。`failed / checks_failed`，原因写明“必需检查再次失败，且上次提醒后工作区没有变化（同一错误、没有进展），停止重试”。`commit` 为空，外部判定器 2/5。

它的讲解（触发条件、系统响应、仍有的限制、下一步怎么验证）在 [docs/resume-evidence.md](../docs/resume-evidence.md#负面案例)。

---

## 录屏分镜（约 3 分钟）

1. **0:00–0:10**　`git clone`，进入目录，`pip install -e ".[dev]"`。说明：本机没有配置任何 API Key。
2. **0:10–0:20**　`python demos\run_demo.py 3`。停在 `conflicts (1)` 那一行和“`[PASS]` 接续之后 notes.txt 逐字节等于用户的内容”。
3. **0:20–0:55**　`python demos\run_demo.py 1`。打开 `run.timeline.txt`，指出 `baseline_result` 和最后那条 `verification_result`；打开 `judge.stdout.txt`，五行 passed。
4. **0:55–1:40**　`python demos\run_demo.py 2`。指出 `project_tests=['failed', 'passed']` 和 `failed-version=db52245788d4 first-patch=db52245788d4 final=06dbc3d1d192`。
5. **1:40–2:15**　`python demos\run_demo.py 4`（负面案例）。指出“没有进展”和 `commit=''`。
6. **2:15–3:00**　（可选）`mvn -B -f aicoder-server/pom.xml test` 的输出，或启动 TUI。

录屏本身留给使用者；以上每一步都可以离线复现（演示 3 完全不需要联网，其余在 Maven 依赖下载过一次之后）。

## 已知限制

- 全部是脚本模型。真实模型在这三条路径上的表现没有测过；仓库里只做过一次真实模型的冒烟调用（不是评测），说明见 [docs/evaluation.md](../docs/evaluation.md)。
- 演示 1、2、4 的外部判定器需要 JDK；第一次运行需要联网下载 Maven 发行版和依赖。
- 演示只覆盖单工作区、本机。Java 任务服务的演示见 [aicoder-server/README.md](../aicoder-server/README.md)。
