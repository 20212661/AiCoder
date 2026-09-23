# AiCoder

AI 结对编程命令行工具。支持自然语言对话来浏览、理解和修改代码库。

## 架构概览

```
aiCoder/
├── aicoder/              # Python 后端
│   ├── main.py           # CLI 入口
│   ├── agent_runtime.py  # AgentRuntime — 用户对话的唯一执行入口
│   ├── mode_definitions.py # 模式语义单一事实源（sniff/plan/act）
│   ├── coders/           # Coder 状态容器 + 提示词模板（不再分流子类）
│   ├── graph/            # LangGraph 节点和状态定义
│   ├── tools/            # 工具注册、执行、权限
│   ├── commands.py       # 斜杠命令系统
│   ├── rpc_io.py         # JSON-RPC 服务（--serve 模式）
│   ├── approval.py       # 审批控制器
│   ├── permission_modes.py  # 从 mode_definitions 派生的权限决策
│   └── tests/            # 后端测试
├── aicoder-tui/          # TypeScript TUI 前端（official-ink 运行时）
│   ├── src/
│   │   ├── index.tsx     # TUI 入口（直接启动 official-ink）
│   │   ├── official-ink/ # 唯一正式 UI 运行时
│   │   ├── hooks/        # 统一 backend hook
│   │   ├── stores/       # Zustand 状态管理
│   │   └── rpc/          # JSON-RPC 客户端和协议定义
│   └── package.json
├── docs/                 # 项目级文档
└── pyproject.toml        # Python 包配置
```

后端唯一主链：`Coder.run()` → `AgentRuntime.run_user_turn()` → LangGraph 图执行。支持 `sniff`（嗅探）、`plan`（规划）、`act`（执行）三种模式，语义由 `mode_definitions.py` 统一定义。TUI 唯一正式运行时为 `official-ink`，通过 JSON-RPC 2.0 over stdio 与后端通信。

## 快速开始

### 环境要求

- Python 3.10+
- Node.js 18+（仅 TUI 开发需要）

### 安装后端

```bash
# 克隆仓库
git clone https://github.com/20212661/AiCoder.git
cd AiCoder

# 创建虚拟环境
python -m venv venv
venv\Scripts\activate     # Windows
source venv/bin/activate  # macOS/Linux

# 安装（开发模式）
pip install -e ".[dev]"
```

### 配置 API Key

```bash
# 方式 1：生成配置文件模板
aicoder config init
# 然后编辑 ~/.aicoder/settings.json 添加 API Key

# 方式 2：环境变量
# PowerShell
$env:DEEPSEEK_API_KEY='sk-your-key-here'
# Linux/Mac
export DEEPSEEK_API_KEY=sk-your-key-here
```

### 启动 CLI

```bash
# 交互模式（默认）
aicoder

# 指定模型
aicoder -m openai/gpt-4

# 非交互模式（单条消息）
aicoder --message "explain this codebase"

# 恢复历史会话
aicoder --list-sessions
aicoder --resume <session-id>

# 也可以用 python -m 方式运行
python -m aicoder
```

### 启动 TUI

```bash
cd aicoder-tui

# 安装依赖
npm install

# 开发模式
npm run dev

# 构建
npm run build

# 运行构建产物
npm run start
```

TUI 会自动 spawn `python -m aicoder --serve` 作为后端子进程，通过 JSON-RPC 通信。

后端唯一主链是 `AgentRuntime + LangGraph`。`Coder` 仅作为状态容器（会话、工具注册、repo）。TUI 唯一正式运行时是 `official-ink`（基于 Ink 框架）。

### 可观测性与基准测试

```bash
# 查看最新会话的执行轨迹（模型调用 token/时长、工具调用、验证结果）
aicoder trace

# 指定会话 / JSON 摘要
aicoder trace <session-id>
aicoder trace --json

# Coding Benchmark（需要 API Key；固定任务 + 确定性校验器）
aicoder benchmark --list
aicoder benchmark                # 全部任务
aicoder benchmark --task fix_import_error --json report.json
```

每次模型调用的 token 用量与时长会记录为 `model_call` 事件（API 未上报时按 4 字符/token 估算并标记 `estimated`），事件持久化到 `.aicoder/events/<session-id>.jsonl`。

### 多模型路由 / 沙箱 / 分发

```jsonc
// ~/.aicoder/settings.json 可选配置
{
  "routing": {  // 便宜任务走 fast 模型（默认关闭）
    "enabled": true, "fast_model": "deepseek/deepseek-chat",
    "fast_modes": ["sniff"], "fast_threshold_tokens": 3000
  },
  "sandbox": {  // shell 子进程资源上限 + 写路径白名单告警（默认关闭）
    "enabled": true, "max_memory_mb": 2048,
    "max_processes": 100, "cpu_seconds": 600, "write_allowlist": [],
    "filesystem": false  // true 时启用真文件系统沙箱（Linux bwrap / macOS sandbox-exec；Windows 不支持）
  }
}
```

沙箱范围如实说明：资源限制（Windows Job Object / POSIX rlimits）与越界写入告警是硬约束+知情同意，**不含文件系统隔离**（需平台级沙箱，规划中）。

安装：`pip install aicoder`（tag 推送后由 publish workflow 自动发布到 PyPI）；TUI 仍需本仓库 `aicoder-tui/` 下 `npm install && npm run start`。

## 运行模式

### 三种执行模式

| 模式 | 命令 | 工具范围 | Shell 策略 |
|------|------|----------|-----------|
| **Sniff**（嗅探） | `/sniff` | 只读探索 | 仅检查命令 |
| **Plan**（规划） | `/plan` | 只读探索 | 仅检查命令 |
| **Act**（执行） | `/act` | 全部工具 | 安全命令自动放行 |

- **Sniff 模式**（只读调查）：读取文件、搜索、查看目录，输出"嗅探报告"格式。不编辑文件。
- **Plan 模式**（只读规划）：读取文件、搜索、查看目录，输出结构化方案。不编辑文件。
- **Act 模式**（实现修改）：可以编辑、写入、运行命令。安全命令自动放行，其余需审批确认。

内置工具：`read_file` / `search_files` / `list_files` / `list_code_defs` / `find_symbol` / `find_references` / `find_definition`（import 链解析）/ `find_importers`（影响面）/ `update_plan`（任务清单）+ `run_shell` / `edit_file` / `write_file`（持久 shell 会话）+ `spawn_agent`（并行只读子任务，act 模式）。

**MCP 工具服务器**：在 `~/.aicoder/mcp.json`（全局）或 `<项目>/.aicoder/mcp.json` 配置 stdio MCP server（Claude Code 兼容格式），工具自动以 `mcp__<server>__<工具名>` 注册，仅在 ACT 模式可见且每次调用需审批。

编辑文件后，验证计划器按改动文件与项目配置自动推导检查（ruff/mypy/tsc/相关测试），失败诊断会回流给模型修复。最近读写的文件进入 WorkingSet，上下文打包会优先携带。

### `edit_format` 的现状

`--edit-format` CLI 参数（`whole`/`diff`/`ask`/`architect`）仅影响系统提示词风格，**不再决定运行时路径**。所有格式统一走 `AgentRuntime + LangGraph`。

## 权限与审批

所有文件编辑和危险操作需要用户审批确认：

- 安全命令（`ls`, `git status`, `cat` 等）自动放行
- 文件编辑（`edit_file`, `write_file`）需要审批
- 危险命令（`rm -rf /`, `mkfs` 等）绝对禁止
- `--yolo` 或 `--auto-approve` 可跳过所有审批（危险命令仍禁止）

详见 [permission-matrix.md](aicoder/docs/permission-matrix.md)。

## 测试

```bash
# 后端测试
pytest

# 后端测试（带覆盖率）
pytest --cov=aicoder

# TUI 类型检查
cd aicoder-tui && npm run typecheck

# TUI 构建
cd aicoder-tui && npm run build
```

## 已知限制

- 仅支持 litellm 兼容的模型 provider
- Benchmark 任务集目前为 5 个示例任务，持续扩充中
- `trace` 的 token 指标依赖 provider 是否在响应中上报 usage（未上报时为估算值）

## 文档

- [RPC 协议](docs/rpc-protocol.md) — 前后端 JSON-RPC 2.0 通信协议
- [权限矩阵](aicoder/docs/permission-matrix.md) — 工具权限和审批规则
- [运行时统一设计](aicoder/docs/runtime-unification.md) — LangGraph 主链架构
- [Typecheck 分类](aicoder-tui/docs/typecheck-triage.md) — TUI 类型错误修复记录

## 许可证

Apache-2.0
