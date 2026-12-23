# AiCoder 求职项目开发计划

2026-12-17 制订 · 面向 Java 后端与 AI 应用开发 · H01–H17、H19–H23 已于 2026-12-17～22 执行并回填验收记录（36 + 5 条验收用例通过），待用户验收；H18 的真实模型实验待测

**演示目标**　在一个小型 Spring Boot 订单项目中，输入“按状态分页查询订单，保留旧接口兼容性”。AiCoder 应能定位相关代码、生成补丁、运行指定测试、根据失败信息修复，并交付带证据的结果。即使模型提前宣布完成、进程中断或测试环境缺失，用户也能知道任务停在哪里。

## 分阶段执行与验收手册

下表链接到八份独立计划。每份按 14～15 小时安排，包含 3 小时验收。总计划第 3 节列修改文件，各阶段手册列执行顺序、范围、反例和结果记录。日期是排期目标，未执行项一律不算通过。

| 阶段与详细计划 | 任务 | 验收场景 | 验收要回答的问题 |
|---|---|---:|---|
| [W1 变更与验证](stages/W1.md) | H01–H03 | 5 | 回答“工具实际改了什么，验证器有没有检查那一版文件”。 |
| [W2 运行状态与交付判定](stages/W2.md) | H04–H06 | 6 | 让程序可以用证据回答“这次任务为何结束，能否交付”。 |
| [W3 多项目验证与自动修复](stages/W3.md) | H07–H09 | 5 | 在真实构建环境中完成一次“测试失败 → 有针对性修改 → 最终测试通过”。 |
| [W4 预算、上下文与界面](stages/W4.md) | H10–H12 | 5 | 用户能看见当前进度、成本和停止原因，长输出不会挤掉下一次修复所需的信息。 |
| [W5 工作区与中断恢复](stages/W5.md) | H13–H15 | 5 | 在不覆盖用户改动的前提下，从最后一个可确认的操作继续任务。 |
| [W6 非交互执行与评测](stages/W6.md) | H16–H18 | 5 | 用同一套外部验收比较开启和关闭修复的差异，公开失败样例与成本。 |
| [W7 Java 任务服务](stages/W7.md) | H19–H20 | 5 | 让本地 Java 客户端可靠地提交、订阅、取消 Python 任务，并能解释进程异常。 |
| [W8 发布与求职验收](stages/W8.md) | H21–H23 | 5 | 让面试官从干净目录复现核心功能，且可以从每条简历描述追溯到代码和结果。 |

**结论规则**　逐项填写通过、失败、阻塞或未执行，保留命令、实际结果与证据位置。阶段全部场景通过才能标记通过。出现失败先修复并复测相关场景，环境或经费缺失标阻塞，独立工作可继续。W6 的协议、离线回归、真实实验分开记录，W7 只依赖 H16。W8 按实际发布范围核对，缩小发布范围不改变前序未完成项的状态。

**日常节奏**　前两次开发先复现和定义接口，中段完成主流程及异常分支，最后一次只做集成、复测和证据归档。工时不足优先缩小承诺范围，保留失败路径测试。

## 1. 范围与时间

按每周 12～16 小时、8 周共 96～128 小时估算。包含开发、测试和文档，模型评测排队时间另计。每周先做可演示版本，剩余时间补异常场景。下表按前一项通过后再进入下一项安排。

| 周次 | 建议日期 | 交付物 | 退出条件 |
|---|---|---|---|
| W1 | 12/17～12/23 | 变更记录和验证入口 | 写错 Python 能检出，查符号不触发验证 |
| W2 | 12/24～12/30 | 运行结果和完成判定 | 模型说完成、预算耗尽、验证失败有不同结果 |
| W3 | 12/31～01/06 | 多项目验证与修复 | 从仓库根目录验证 TUI 与 Maven 样例 |
| W4 | 01/07～01/13 | 预算、上下文和过程展示 | 录制第一版端到端演示，可开始投递 |
| W5 | 01/14～01/20 | 中断恢复和工作区保护 | 重启后不重复写入，外部修改得到保留 |
| W6 | 01/21～01/27 | 非交互执行与评测 | 同条件比较两版，有可复查的失败样本 |
| W7 | 01/28～02/03 | Java 任务服务最小版 | 可提交、查询、订阅和取消本地任务 |
| W8 | 02/04～02/10 | 发布候选和面试材料 | 新环境能复现，简历每一项有证据 |

**取舍**　若只有四周，把 W6 的小规模对照实验移到 W4，暂缓复杂压缩和 TUI 美化。Java 后端岗优先时可在 W4 后先做 H16 的协议与 H19、H20，再补恢复与评测。AI 工程岗优先时完成 W1～W6，W7 用于扩大评测和失败分析。保留 Python、LangGraph、现有 RPC 与 TUI，避免同时重写入口。

## 2. 对标能力如何落到验收

| 参考 | 借鉴范围 | AiCoder 的验收依据 |
|---|---|---|
| [Claude Code Hooks](https://code.claude.com/docs/en/hooks) | 停止前检查 | H06 用内置判定器阻止缺少证据的成功，暂缓开放外部脚本 |
| [Codex 非交互模式](https://developers.openai.com/codex/noninteractive) | 机器可消费的执行结果 | H16 同一个 Runtime 供本地 CLI、评测与 Java Worker 调用 |
| [Gemini CLI 恢复操作](https://geminicli.com/docs/cli/commands/) | 工具操作前状态 | H13～H15 恢复前核对文件版本，保留外部修改 |
| [OpenHands SDK](https://github.com/OpenHands/software-agent-sdk) | 工作区抽象 | H13 提供本地与临时工作区，容器后端列入扩展 |

## 3. 按合并顺序拆分开发任务

路径默认相对仓库根目录。标为“新增”的文件是设计建议。每次合并附一个失败用例、修复后的测试结果和一份脱敏执行样例。每周最后留出约四分之一时间做集成和回归。

### W1 · P0　先证明写入能触发验证

- [x] **H01 固定基线**。记录当前提交、未提交差异、Python/Node 版本和测试命令。单独建立可用虚拟环境，避免依赖本机旧 venv。复用 aicoder/tests/test_graph_act.py 的脚本模型，新增 test_harness_e2e.py。模型可替换，工具、临时文件系统、图路由和验证器使用真实实现。先让“写坏 bad.py”用例失败，保存失败输出。旧工作区改动单独保留，不混入本轮重构。
- [x] **H02 统一变更语义**。改 aicoder/tools/result.py、tools/handlers/{write_file,edit_file}_handler.py、coders/touched_files.py、graph/state.py、graph/nodes.py。保留 meta.files 给检索和旧消费者，新增结构化 effects，包含 action、相对路径、写入前后摘要。工具报告单步效果，由一处归并到运行级 TouchedFiles，移除重复记录。失败、拒绝、同内容写入均不算有效变更。Shell 变更先标为待核对，H13 再补差异扫描。
- [x] **H03 统一验证执行入口**。改 verification/{types,planner,runner}.py、permission_service.py 和 graph/nodes.py。验证任务携带 argv、cwd、timeout、required；复用工作区和命令授权策略，替换拼接命令加 shell=True。优先使用当前 Python 解释器。仅真实变更触发检查，检索命中的路径不触发。未获授权、缺少解释器、执行超时分别记录原因。先完成执行约束再启用自动验证。

**验收**　新增 6 例，分别覆盖写坏文件、编辑破坏语法、只读查找、写入相同内容、拒绝写入、带空格的路径。检查实际文件、verification_result 事件和进程退出码。不能仅断言进入过 verifying 阶段。

### W2 · P0　由运行时决定是否交付

- [x] **H04 拆分状态生命周期**。改 agent_runtime.py、agent_app_runner.py、graph/state.py、tools/result.py 和 runners 注册表。session_id 关联会话，task_id 标识目标，run_id 标识一次尝试，tool_call_id 标识一次调用。复用现有 task_thread_id 的关联信息，保留 RPC turn_id。默认会话不再共用运行注册键。模型调用前只清理单步数据，保留变更、拒绝、重复计数和预算。连续两轮任务不可继承对方的失败或文件。
- [x] **H05 定义执行结果**。新增 aicoder/harness/result.py。RunResult 包含 status、finish_reason、final_response、changed_files、checks、usage、run_id。phase 只表示图执行阶段。老的 Coder.run() 继续返回文本，增加结构化入口。异常路径也持久化终态，禁止写两次终态事件。events/types.py 和序列化器兼容无 run_id 的旧事件。
- [x] **H06 新增完成判定器**。新增 harness/completion.py，改 graph/workflow.py、graph/nodes.py、coders/base_coder.py。将无工具、拒绝、验证终止、预算耗尽等分支汇入 evaluate_completion，再进入只负责输出与存档的 finalize。任务开始时记录必需检查，模型不得自行降低要求。结果与工作区版本绑定，重写代码使旧证据失效。仅在成功、用户已启用自动提交且修改归属明确时提交。同一文件已有用户改动时跳过自动提交，保留 diff。

| 场景 | 结果 | 后续动作 |
|---|---|---|
| 只读问答已回答 | succeeded | 无需强制跑代码测试 |
| 明确要求改代码却没有有效修改 | 未满足条件 | 允许继续，耗尽后报告原因 |
| 最终版本全部必需检查通过，验收条件满足 | succeeded | 输出证据与差异 |
| 缺失验证环境或无法确定变更范围 | unverified | 列出缺少的证据 |
| 必需检查失败且可修复 | running | 转入修复，超过修复上限则 failed |
| 关键操作被拒绝且无可行替代 | blocked | 说明阻塞操作，不重复索要审批 |
| 预算用完或用户取消 | budget_exhausted / cancelled | 保存进度，禁止继续执行或自动提交 |

**验收**　参数化测试上表，再测“测试通过后又改文件”“编辑后再调用一次模型”“同一会话连续两项任务”。每个终态仅发一次事件。CLI 文本输出仍可用。

### W3 · P0　完成一个真实 Java 修复流程

- [x] **H07 识别项目边界**。新增 verification/project.py。由改动文件向上查找最近的 pyproject.toml、package.json、tsconfig.json 或 pom.xml，止于工作区根。按子项目聚合、去重。统一 policy.py 与 planner.py 的扩展名及任务级别，包含 tsx、jsx。无法识别时给出原因。先支持 Python、当前 TUI 和单模块 Maven。
- [x] **H08 建立可控的订单样例**。新增 examples/order-service/，固定 JDK、Maven Wrapper 与依赖版本。准备订单列表、旧接口和最小测试。验收脚本放在被修改目录外，检查状态过滤、分页边界、空结果、旧接口兼容性。先证明初始版本失败、参考补丁通过。Windows 与 Linux 使用对应 Wrapper。记录运行前已有失败。
- [x] **H09 有限修复循环**。改 verification/planner.py、recovery/{engine,policy}.py、graph/nodes.py。写入后跑轻量检查，结束前跑受影响子项目的必需测试。提取失败测试、位置、简短错误和上次修改。相同错误且工作区无变化时停止盲重试。默认最多两次修复，可配置。区分已有失败、新增失败和环境错误。确认 Function Calling 与 CoT 两条路径下一次请求都收到反馈。

**验收**　从仓库根修改 TUI 的 .tsx 时，在 aicoder-tui 下执行 npm run typecheck。用脚本模型先给出漏掉分页边界的补丁，再根据真实测试失败修复。保留两次测试输出和最终 diff。真实模型另行评测。

### W4 · P1　控制成本并让结果可见

- [x] **H10 预算与停滞**。新增 harness/budget.py，改 agent_app_runner.py、observability/{usage,trace}.py。将固定 5 轮改为可配置上限，分别统计模型、工具、修复次数及耗时。执行前检查剩余预算，协调 LangGraph 步数上限。Token 标记 measured、estimated 或 unknown，缺数据不能计为零。相同动作、结果与工作区版本重复时先给提示，再按策略停止。
- [x] **H11 保护上下文**。改 context/{packer,working_set,condense,tool_trace_policy}.py。给用户目标、项目规范、未完成条件、最近失败与关键文件预留空间。对旧输出按相关性截断，保持工具调用和结果成对。记录各项占用与舍弃原因。先测现有排序，再决定是否引入新检索算法。
- [x] **H12 打通 RPC 和 TUI**。改 aicoder/rpc_io.py、docs/rpc-protocol.md、aicoder-tui/src/rpc/protocol.ts、hooks/useBackend.ts，新增 runStore。增加 run/started、run/progress、verification/result、run/finished。显示当前步骤、改动数、检查结果、预算和停止原因。按 run_id 与事件序号去重，idle 只代表空闲。保留原有审批交互。

**验收**　运行同一任务的成功、测试失败、预算用完三种脚本。对比事件日志、CLI 与 TUI 的最终结果。提交一段 90 秒演示及一张时序图。至此可作为首版求职项目。

### W5 · P1　中断后安全继续

- [x] **H13 建立变更基线**。新增 workspace/baseline.py，接入 coders/touched_files.py、repo.py 与 run_shell_handler.py。记录初始 HEAD、已暂存、未暂存及未跟踪文件的相关摘要。对允许执行的写命令比较前后差异。无法确定归属时保留人工审查。评测使用独立临时副本，避免污染用户工作区。Git 工作区隔离不提供进程隔离。
- [x] **H14 持久化恢复点**。改 graph/checkpointer.py、agent_app_runner.py、recovery/checkpoint_guard.py 和 events/file_store.py。每次有副作用的动作先写开始事件，完成后记录结果和文件摘要，再保存检查点与最后事件序号。恢复时核对任务标识、执行尝试、剩余预算和工作区。已完成且摘要一致的写入可复用，只有开始事件的动作先核对实际结果，无法确定时停止等待确认。禁止默认把新消息解释为批准待审批动作。
- [x] **H15 增加恢复命令**。改 main.py、commands.py、session/restore_bundle.py。第一版支持列举任务、查看差异、按任务恢复。仅对独立临时工作区支持整轮丢弃。用户目录暂不提供无条件覆盖恢复。检查点内容排除凭据和无关文件。（2026-12-18 执行：列表、差异、按任务恢复已做；整轮丢弃没有做，`session/restore_bundle.py` 没有改，见 [W5.md](stages/W5.md)）

**验收**　在写入前、写入后未记录完成、记录完成后分别模拟终止进程。验证无重复追加、审批未被跳过。再由用户手动改同一文件，恢复必须报告冲突并保留原内容。测试同一会话两次合法的相同工具请求不会被错误去重。

### W6 · P1　证明改进是否有效

- [x] **H16 非交互入口**。在 main.py 增加拟议命令 aicoder exec --json，复用 H05 的结构化结果。标准输出每行一个 JSON 事件，诊断走标准错误。固定事件字段 schema_version、task_id、run_id、seq、kind、payload。记录退出码映射，只有成功返回 0。非交互模式遇到缺失授权返回 blocked。增加契约测试确保最后一条是终态。（2026-12-18 执行：协议见 [exec-protocol.md](exec-protocol.md)；无人应答的审批记为 `blocked / approval_unavailable`，与“用户拒绝”分开；`--script` 用脚本模型运行，供无密钥回归）
- [x] **H17 分离回归与真实模型评测**。改 benchmark/{runner,tasks}.py 和 .github/workflows/ci.yml。保留原有 20 题，新加 12 题，跨文件修改、子项目验证、失败修复、中断恢复各 3 题。每题包含干净初始状态、外部判定器和参考解。CI 只运行无密钥脚本模型及判定器自测。真实模型按需运行并单独归档。评测进程独立设置工作目录，避免并发改变全局 cwd。（2026-12-18 执行：每题一个 `aicoder exec` 子进程、一个工作目录；判定器自测与两遍无密钥回归进 CI；说明见 [evaluation.md](evaluation.md)）
- [ ] **H18 对照实验**。先选 6 道可自动验收的题，固定模型版本、提示、工具权限、任务种子、预算及初始仓库。A 组关闭自动修复，B 组开启，其余配置相同。每组每题独立跑 3 次，共 36 次。先用 1 题估算费用并设总额上限。两个组使用同一外部判定器。单独实验上下文压缩时固定修复策略。保存提交号、配置、每题日志和失败分类。（2026-12-18：计划、估费、逐槽记录、汇总与复算的代码已完成并用脚本模型演练过；**真实模型实验未运行**——本机没有模型密钥，也没有批准预算，36 个槽位逐个标记为未运行，待测，没有结论）

| 指标 | 计算口径 |
|---|---|
| 任务通过率 | 外部判定器通过次数 / 全部启动次数，另列环境异常 |
| 误报完成率 | 自报成功但外部判定失败次数 / 自报成功次数 |
| 修复成功率 | 首次必需检查失败后最终验收通过次数 / 首次必需检查失败次数 |
| 成本与延迟 | 报告总调用、输入输出 Token、耗时中位数、总费用除以成功次数 |

分母为零记为不适用。缺真实用量或价格依据时注明估算或缺失。报告每题原始结果，小样本只用于发现趋势。脚本模型结果不能计入真实模型成功率。原报告 20/20 仅代表旧题集，不能直接与新题集比较。

### W7 · P1　面向 Java 岗位的最小任务服务

- [x] **H19 先实现单机任务 API**。新增独立目录 aicoder-server/。Spring Boot 管理任务，第一版用单数据库和有界线程池，每个任务启动独立 Python 子进程。只接受已登记的本地样例工作区与需求文本，默认仅本机访问。数据库 tasks 保存状态与版本，task_events 对 run_id、seq 建唯一约束。Java 管理排队和进程，Python 负责执行和验收。（2026-12-21 执行：`aicoder-server/`，Spring Boot 3.5.16 加一个嵌入式 H2 文件库；`tasks` 对幂等键唯一，未结束的任务对工作区唯一，`task_events` 对 run_id、seq 唯一；请求只有登记的工作区名称、需求文本和幂等键。规则和已知限制见 [task-service.md](task-service.md)）
- [x] **H20 打通四个接口**。POST /tasks 创建，GET /tasks/{id} 查询，GET /tasks/{id}/events 用 SSE 订阅，POST /tasks/{id}/cancel 取消。用幂等键避免重复创建，按事件序号断线续传。子进程异常退出且没有终态记录时标记 interrupted。取消先请求正常停止，超时清理所属进程树。状态版本避免迟到事件覆盖终态。（2026-12-21 执行：四个接口都已接入。“请求正常停止”靠给 `aicoder exec` 新加的 `--stop-file`——Java 没有可移植的办法给子进程发信号；终态只在进程退出、整条流与退出码核对之后才写；服务重启后把未结束的任务标成 interrupted 并结束遗留的 Worker；已接受的任务每次提交立刻落盘，不因服务崩溃消失）

**验收**　重复请求只创建一个任务，两个样例任务输出互不混入，SSE 重连无缺口，取消后不再写文件。服务重启后能识别未结束任务，禁止直接重复执行。首版只支持可信本地样例。Redis、消息队列、远程多租户、自动扩缩容留到有实际需求时。

### W8 · P1　交付求职材料

- [x] **H21 整理可复现仓库**。更新 README.md、CHANGELOG.md、docs/rpc-protocol.md，新增 docs/architecture.md、docs/evaluation.md。提供 Windows 快速启动、已验证的依赖版本、无密钥脚本演示、真实模型配置方法和已知限制。在干净目录实测一次，检查日志和录屏不含密钥及私人路径。（2026-12-22 执行：README 重写，`docs/architecture.md`、`docs/resume-evidence.md`、`demos/` 新增；仓库外的干净目录、新建虚拟环境实测，五个用例通过，见 [W8.md](stages/W8.md) 和 [evidence/W8/](stages/evidence/W8/README.md)。**录屏没有做**，只有分镜；只在 Windows 11 上验证）
- [x] **H22 准备三段演示**。① 订单查询从需求到验收。② 模型过早结束、检查失败并修复。③ 写入后中断、恢复时发现用户更改。每段保留输入、关键事件、最终 diff 和独立测试结果。标明脚本模型或真实模型。录屏配一个可离线复现的失败案例。（`demos/run_demo.py`：三段各从干净样例连续复跑两轮，逐条核对并留下证据；配录屏的失败案例是演示 4。全部是脚本模型）
- [x] **H23 简历证据核对**。为每条技术陈述关联代码、自动化测试和演示。优先讲清三个取舍，为什么保留 LangGraph、为什么旧验证结果会失效、为什么中断后不能保证任意外部操作恰好执行一次。未完成的 Java 服务或未测得的提升数字不写入简历。（[resume-evidence.md](resume-evidence.md)：13 条主张各对应代码、测试、演示和局限；三个取舍；90 秒介绍和 5 分钟讲解；没有提升数字）

## 4. 每次合并前的检查

在仓库根目录、已安装开发依赖的可用 Python 环境下执行。以下为现有测试入口，新增测试随对应任务补入 CI。

~~~powershell
python -m pytest -q aicoder/tests/test_graph_act.py aicoder/tests/test_verification_planner.py aicoder/tests/test_verification_policy.py aicoder/tests/test_verification_runner.py
python -m pytest -q aicoder/tests/test_checkpoint_recovery.py aicoder/tests/test_recovery_routing_trace.py aicoder/tests/test_rpc_e2e.py aicoder/tests/test_benchmark.py aicoder/tests/test_exec.py aicoder/tests/test_experiment.py
python -m pytest -q aicoder/tests
python -m aicoder benchmark --selftest
python -m aicoder benchmark --script --jobs 4 --expect pass
python -m aicoder benchmark --script --claim --jobs 4 --expect fail
mvn -B -f aicoder-server/pom.xml test
npm --prefix aicoder-tui run typecheck
npm --prefix aicoder-tui run test
npm --prefix aicoder-tui run build
python demos/run_demo.py all --rounds 2
~~~

三条 `aicoder benchmark` 命令都不需要密钥（W6 / H17）：判定器自测，32 题参考解必须全部通过外部判定，32 题“自称完成”必须全部不通过且没有一次运行自报成功。`python demos/run_demo.py all --rounds 2`（W8 / H22）是三段演示各两轮，演示 3 只要 Python 和 Git，演示 1、2 需要 JDK；同样不需要密钥。真实模型的评测与 A/B 实验按需另行运行，见 [evaluation.md](evaluation.md)。`mvn … test`（W7 / H19–H20）同样不需要密钥，需要 JDK 17 以上和能运行 `aicoder` 的 Python 环境：一半用例用假 Worker，其余起真实的 `aicoder exec --script` 子进程和一个被强杀再重启的真实服务进程。

**第一批提交建议**　先独立提交 H01 的失败复现与期望行为，再提交 H02 的数据契约，最后提交 H03 的受控执行与图集成。三次提交在同一开发分支验证，测试全部通过后再合并。第一周暂不改动模型 Provider、整套 TUI、Java 服务及目录结构。

## 5. 后续扩展的启动条件

| 候选项 | 什么时候值得做 |
|---|---|
| 外部 Hooks 与 Skills | 至少两个项目需要自定义同一生命周期，且权限与超时策略已统一 |
| Docker 执行后端 | 需要运行不受信任仓库或复现跨机器环境时，先完成隔离设计再运行 |
| SubAgent 并行 | 单 Agent 的通过率和成本已有基线，可测量并行带来的收益，且工作区可隔离 |
| 向量索引和新排序算法 | 失败归因显示关键文件召回不足，并已建立文件级检索评测 |
| 扩大到 100 题 | 首批任务的判定器稳定、真实模型费用可控、能重复运行 |
