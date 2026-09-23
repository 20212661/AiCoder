# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- **Subagents** (`spawn_agent` tool, `aicoder/subagent.py`) — 1-5 parallel
  read-only investigation tasks, each in its own Coder/session (fresh
  context, own WorkingSet, own event file — visible in `aicoder trace` as
  `sub-*` sessions), silent IO, bounded parallelism (3), 300s timeouts.
  Read-only modes only (sniff/plan): unattended act-mode subagents are
  deliberately future work pending an auto-approval policy decision
- **Dependency-graph navigation** — `find_definition` resolves symbols
  through the import chain (from_file → imported module → repo file →
  definition line); `find_importers` lists a module's importers for blast
  radius; editing a file now bumps its importers in the WorkingSet via
  the `dep` weight, keeping context on the affected files
- **Cost accounting** (`aicoder/observability/cost.py`) — per-call USD
  estimates from litellm's local price map (unknown models honestly
  omitted); `model_call` events carry `cost_usd`, `aicoder trace` shows
  session totals
- **Benchmark expanded to 20 tasks** — 15 new fixtures (loop bounds,
  string concat typing, exception scope, mutable defaults, dict.get
  semantics, slice bounds, inverted conditionals, keyword args, f-strings,
  missing returns, order-preserving dedupe, class vs instance attributes,
  strip charsets, max/min swap, reversed ranges); harness hardened:
  validators clear+disable `__pycache__` (a size-neutral fix on the same
  mtime tick would otherwise validate the OLD bytecode) and treat
  validator timeouts as failures
- **Filesystem sandbox providers** (`aicoder/tools/fs_sandbox.py`) —
  opt-in (`sandbox.filesystem: true`) real write isolation where the
  platform provides it: bubblewrap on Linux, sandbox-exec profiles on
  macOS; Windows reports unavailable (AppContainer is the planned path —
  Job Object caps + write guard remain); wrappers fail closed on unknown
  argv prefixes

## [0.10.0] — 2026-09-23

### Added

- **MCP client support** (`aicoder/mcp/`) — external tool servers over stdio
  JSON-RPC 2.0 (initialize / tools/list / tools/call), no SDK dependency:
  - config from `~/.aicoder/mcp.json` (global) + `<root>/.aicoder/mcp.json`
    (project entries win), Claude Code compatible `mcpServers` format
  - discovered tools register as `mcp__<server>__<tool>` with their native
    JSON Schema (ToolSpec.raw_parameters_schema — FC runners use it verbatim,
    CoT XML params coerce strings back to schema types)
  - visible in ACT mode only, every call approval-gated ("ask" fallback);
    per-server failure isolation (broken server → warning + zero tools,
    never blocks session startup); UTF-8 forced on pipes for Windows
- **Structured plan state + TUI progress** — `update_plan` tool (full-list
  replacement semantics, id-stable steps pending/running/completed/failed)
  maintains a live checklist: injected into the packed context so the model
  stays oriented across condensation, pushed to the TUI via `plan/update`
  notification and rendered as a Plan panel (○/◐/✓/✗ with progress count)
- **Prompt caching** — Anthropic models get explicit ephemeral
  `cache_control` breakpoints (last system block + final message); OpenAI/
  DeepSeek benefit automatically from the stabilized prefix (instructions
  before volatile runtime state). Cache hit/miss tokens captured into
  `model_call` events and shown by `aicoder trace`
- **Persistent shell session** — `run_shell` keeps its working directory
  across calls (marker-protocol state capture, no long-lived shell process).
  Running through the real shell fixes compound commands (`&&`), pipes,
  redirects and `cd` itself, which the previous shlex-split no-shell
  execution silently broke. Windows: UTF-8 forced (chcp 65001), commands run
  via a temp `.cmd` file so embedded double quotes survive argv passing,
  real exit codes propagate; secret-looking env vars scrubbed from children
- **Project instruction loading** — `AGENTS.md` / `CLAUDE.md` (project) and
  `~/.aicoder/AGENTS.md` (global) load into the packed system section
  before volatile state (cache-friendly prefix), mtime-cached
- **FC runner streaming** — content / reasoning_content / tool-call deltas
  accumulated across chunks; usage (incl. cache fields) from whichever
  chunk reports it; CoT runner also streams `reasoning_content`
- **Multi-model routing** (`aicoder/routing.py`) — deterministic rules
  (fast modes like sniff; small contexts without active plan steps) route
  to a fast model configured in settings.json; disabled by default, main
  model everywhere otherwise; router decisions visible in output and trace
- **Sandbox-lite for shell children** (`aicoder/tools/sandbox.py`) —
  resource caps (Windows Job Object with memory/process limits +
  kill-on-close via ctypes; POSIX rlimits RLIMIT_AS/NPROC/CPU via preexec)
  plus a write-path guard: redirections and package-manager installs
  targeting paths outside the allowlist (workspace + temp dir by default)
  trigger an explicit extra approval. Honest scope: resource enforcement +
  informed consent, NOT filesystem isolation
- **TUI markdown + syntax highlighting** — zero-dependency markdown parser
  (code fences, headings, lists, quotes, inline bold/italic/code/links)
  and a generic regex tokenizer (keywords/strings/comments/numbers/
  decorators) render assistant messages and code blocks in color
- **PyPI publishing** — `publish.yml` workflow (build → twine check →
  trusted-publishing upload on `v*` tags); wheel verified to ship queries,
  mcp package and test fixtures

### Fixed

- CoT runner also streams `reasoning_content` and captures cache usage fields
  from the final chunk

## [0.9.0] — 2026-09-22

### Added

- **WorkingSet context tracking** (`aicoder/context/working_set.py`) — files touched
  by recent agent activity (read/write/search/error/explicit) are ranked by event
  weight × 15-minute half-life decay and feed a new `working_set` tier in the repo
  ranker (between focused and git-edited), so packed context prefers files the
  current task actually touches
- **Symbol index + navigation tools** (`aicoder/context/symbol_index.py`) —
  tree-sitter based `find_symbol` / `find_references` agent tools returning exact
  definition/reference sites (`file:line`); per-language queries and per-file tags
  are cached (queries shared process-wide, tags mtime-invalidated, walks pick up
  new/edited files on every lookup). Both tools are read-only and visible in all
  three modes
- **Verification planner** (`aicoder/verification/planner.py`) — `verify_node` now
  derives tasks from changed files and project config instead of hardcoded
  commands: ruff when `[tool.ruff]` is configured (flake8 fallback), mypy only when
  the project configures it, `tsc --noEmit` for TS when tsconfig exists, and a
  pytest task planned ONLY when related test files resolve (never the full suite)
  at standard level so relevant tests run in act mode
- **Edit-Verify feedback loop** — failed verification rounds now surface the actual
  diagnostics (per-task status + output preview) to the model as a synthetic
  observation, so the next round can repair instead of only seeing a generic
  recovery hint; failing files are also recorded in the WorkingSet
- **`aicoder trace` observability command** — renders the persisted session event
  log (`.aicoder/events/<session-id>.jsonl`) as a per-iteration timeline: model
  calls (tokens / duration), tool calls and outcomes, verification results,
  recovery decisions, with aggregate summary; `--json` for machine-readable output
- **Model usage metrics** — every LLM call in both runners records a `model_call`
  event (input/output tokens, duration; estimation flagged when the API reports
  no usage), feeding `trace` and the benchmark
- **Coding Benchmark harness** (`aicoder benchmark`) — fixed tasks with staged
  fixture repos and deterministic validators (never transcript-based); metrics
  per task (success, latency, model/tool calls, tokens) read from the same event
  log; ships with 5 tasks (fix-import, add-validation, rename-symbol,
  off-by-one, write-module); validators and harness fully tested offline

### Fixed

- tree-sitter provider selection: `symbol_index` imports `tree-sitter-languages`
  (parsers bundled in the wheel, offline-safe) directly instead of `grep_ast.tsl`,
  which prefers `tree-sitter-language-pack` — pack ≥1.9 downloads parser binaries
  from GitHub at runtime and times out on restricted networks

- **Turn envelope on RPC notifications** — `--serve` assigns a `turn_id` per user
  input and injects it into all turn-scoped notifications (stream/tool/approval);
  `ready`/`status/update` now carry `session_id`; TUI config store tracks it
- **Session Resume UI** — `/sessions` opens a picker (first message, age, message
  count, model per entry); Enter resumes via the existing `session/resume` RPC and
  clears the local transcript. Activates the previously dead `listSessions` API
- **TUI unit tests** — vitest suite (23 tests) covering chat store semantics
  (token batching, intermediate finalize, call_id pairing), approval queue,
  config normalization, slash-command filtering, and the RPC client
  (response pairing, error/disconnect rejection, notification dispatch)
- **CI**: error-class ruff gate (`E9,F63,F7,F82`) on the backend job; `npm test`
  added to the TUI job

### Changed

- `protocol.ts` is now the single source of protocol truth: all backend
  notifications and requests are typed (previously `error`, `tool/warning`,
  `generation_cancelled`, `parse_error`, `shutdown`, `user_input`, `model/switch`
  were missing; `stream/finalize.is_intermediate` and tool `call_id` were typed
  ad-hoc at call sites); `useBackend` wires handlers via typed `onNotification`
- Version aligned: `pyproject.toml` was still `0.7.0` while CHANGELOG was at `0.8.0`

### Removed

- **LangChain experimental runtime** (`aicoder/langchain_runtime/`, `--runtime` CLI flag)
  - The LangGraph pipeline (formerly mislabeled `--runtime legacy`) is the sole runtime:
    `main → Coder → AgentRuntime → LangGraph`
  - Deleted alongside its 84 dedicated tests and 8 design docs — the main chain
    already covers its capabilities (tools went through ToolExecutor; no streaming/
    interrupt/checkpointer integration ever landed)
  - Removed `langchain`, `langchain-core`, `langchain-litellm` from dependencies
- **TUI legacy dead code** (~26,000 lines, 152 files)
  - `src/ink/` (decompiled Ink framework fork), `src/native-ts/` (yoga port),
    `src/components/`, `src/design-system/`, `src/adapters/`, `src/renderers/`,
    `src/types/`, `src/utils/`, `src/tui.ts` — all unreachable from the entry point
  - Pruned 27 npm dependencies that only served the dead code; runtime deps are now
    `ink`, `react`, `zustand` only; `tsc --noEmit` passes with 0 errors

### Fixed

- **Backend cwd resolution in packaged TUI** — `resolveBackendRoot()` replaces the
  fragile triple-`..` relative path: honors `AICODER_BACKEND_PATH`, then detects the
  bundled (`dist/`) vs source (`src/rpc/`) layout by locating `aicoder/__init__.py`
- **Duplicate Esc cancellation** — Esc/Ctrl+C during streaming are handled solely by
  `App.tsx`; `InputBox` no longer fires a second `cancel/generation` RPC
- **Concurrent same-name tool calls mis-updated** — backend now tags
  `tool/call_started|finished` notifications with a `call_id`; the chat store pairs
  results by id (name-based matching kept only as legacy fallback, first-match)
- **User-rejection state lifecycle** — rejection is recorded as turn-scoped graph
  state (`user_rejected_tool`) instead of `ExecutionState.did_reject_tool`, which
  `model_node` resets each loop iteration; sibling approved calls in the same round
  no longer produce fake "Skipped: previous tool was rejected" failures
- Five latent `F821 undefined-name` issues found by the new lint gate: missing
  `SummaryBlock` TYPE_CHECKING import in `context/condense.py`; missing
  `Path`/`ToolObservation` imports in two test files (mock lambdas that would
  NameError if ever invoked)
- `listSessions` return type corrected to the real `SessionSummary` shape
  (session_id/first_message/updated_at/... — was `{id, title, created}`)

## [0.8.0] — 2026-05-14

### Added

- **CLI interactive mode for LangChain runtime** (`aicoder --runtime langchain`)
  - Enters interactive loop when `--message` is omitted
  - `/quit`, `/exit` to exit; `/clear` to clear history
  - Unsupported slash commands produce a warning without calling the agent
  - Session JSON persisted after each successful turn via `persist_langchain_turn()`
  - Agent errors: `tool_error` output, no session save, loop continues
  - `KeyboardInterrupt` and `EOFError` handled identically to legacy runtime
- **`aicoder/langchain_runtime/session.py`** — `persist_langchain_turn()` helper extracted from inline code
- **`aicoder/langchain_runtime/interactive.py`** — `run_langchain_interactive()` CLI interactive loop
- **17 new tests** (84 total, up from 67) covering interactive loop, session helper, and integration

### Changed

- `base_coder.py` langchain branch: `--message` path now uses `persist_langchain_turn()`; no-message path calls `run_langchain_interactive()` instead of printing a warning
- Updated `docs/langchain-runtime-status.md` — Phase 5 from planned to implemented; regression matrix updated to 122 tests across 4 files

### Limitations (unchanged)

- TUI `--serve langchain` interactive mode not supported (`rpc_io` loop not adapted)
- Streaming not supported (synchronous `agent.invoke()`)
- `interrupt` / `checkpointer` not integrated — next phase entry point
- Middleware rate-limit / retry modules degrade to no-op (`langchain` version constraint)

## [0.7.0] — 2025-05-14

### Added

- **Experimental LangChain runtime** (`--runtime langchain --message "..."`)
  - Opt-in bypass using `langgraph.prebuilt.create_react_agent`
  - `StructuredTool` wrappers delegating to existing `ToolExecutor` pipeline (no direct file/shell access)
  - Error handling middleware (`wrap_tool_call`) with graceful degradation
  - Structured output (`AICoderResponse`) when agent supports `response_format`
  - Session persistence: user/assistant turns saved to session JSON
  - `recursion_limit=25` on `agent.invoke()` to prevent runaway loops
  - 67 tests, 8 design documents (approval, session/checkpoint, interactive loop, tools contract, migration)
- **Session federation module** — `TaskThread`, `SessionLink`, `FederationPolicy`, restore bundle
- **Context system** — packer, policies, condense, summarizer, repo map, snapshot
- **Debug/observability** — context trace, dump helpers, condense trace
- **Event system** — persistence (file store), replay, serializer, step store
- **Recovery** — checkpoint guard, engine, policy
- **Verification** — policy (debounce), runner (syntax check, test runner)
- **Parsers** — CoT JSON action, CoT XML tool, function calling
- **Messages** — conversion (LangChain ↔ aicoder), types
- **Modes** — config, definitions, context policy, tool trace policy
- **CI workflow** — backend, tests-core-v16x, tests-regression-v13-v15, tui

### Fixed

- **RPC E2E test stability** — resolved `BrokenPipeError`/`OSError` in `test_rpc_e2e.py`
  - Root cause: `aicoder/session/` package shadowed `aicoder/session.py` module, causing `ImportError` on `--serve` startup
  - Fix: moved `session.py` → `session/core.py`, re-exported public API from `__init__.py`
  - Test harness: pipe-close race handling, stderr diagnostics, graceful subprocess shutdown
- **Backend crash on disconnect** — transport disconnect checks and state synchronization
- **Approval blocking** — resolved blocking approval and disconnect handling

### Changed

- `RunShellArgs.timeout` typed as `int` (was `str`), auto-converted for `ToolCall.params`
- `Coder.__init__` now initializes `self.runtime = "legacy"` explicitly
- `langchain>=0.3.0` added as explicit dependency in `pyproject.toml`
- TUI: removed deprecated `useOfficialBackend`, consolidated hooks and stores
- Graph state: added federation fields (`task_thread_id`, `federation_context`, `federation_trace`)

### Design Documents (not implemented)

- LangChain runtime approval/interrupt integration
- Session/checkpoint design (thread_id mapping, side-effect recovery)
- Interactive loop design (CLI/TUI split, command handling)
- Tools contract and safety boundary
- LangChain runtime migration overall plan

## [0.6.0] — 2025-05-12

### Added

- LangGraph agent runtime with Ink TUI system
- Sniff mode for workspace reconnaissance
- Plan/act mode with mode-aware permission gating
- Structured approval request for tool executor
- Approval required for file edit and write handlers
- Slash commands, model picker, plan mode UI
- RPC improvements for TUI communication
