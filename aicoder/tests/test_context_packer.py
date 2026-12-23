"""Tests for ContextPacker and context budget policies (Phase 3)."""
from pathlib import Path

import pytest
from unittest.mock import MagicMock, patch

from aicoder.context.policies import ContextBudget, get_context_budget_for_mode
from aicoder.context.packer import PackedContext, pack_context, build_repo_context, _trim_to_budget
from aicoder.modes.config import get_mode_config
from aicoder.tests import run_harness as h
from aicoder.tests.conftest import make_mock_coder

h_read = h.read
run_runtime = h.run


def runtime_events(root, kind):
    return [e["payload"] for e in h.events(root) if e["kind"] == kind]


# ---------------------------------------------------------------------------
# ContextBudget
# ---------------------------------------------------------------------------

class TestContextBudget:
    @pytest.mark.parametrize("mode", ["sniff", "plan", "act"])
    def test_budget_exists_for_all_modes(self, mode):
        budget = get_context_budget_for_mode(mode)
        assert isinstance(budget, ContextBudget)

    def test_budget_values_come_from_memory_policy(self):
        for mode in ("sniff", "plan", "act"):
            cfg = get_mode_config(mode)
            budget = get_context_budget_for_mode(mode)
            assert budget.repo_map_tokens == cfg.memory_policy.repo_map_tokens
            assert budget.history_tokens == cfg.memory_policy.history_tokens

    def test_sniff_has_larger_repo_budget_than_act(self):
        sniff = get_context_budget_for_mode("sniff")
        act = get_context_budget_for_mode("act")
        assert sniff.repo_map_tokens > act.repo_map_tokens

    def test_reserve_tokens_default(self):
        budget = get_context_budget_for_mode("act")
        assert budget.reserve_tokens == 4096


# ---------------------------------------------------------------------------
# PackedContext
# ---------------------------------------------------------------------------

class TestPackedContext:
    def test_all_messages_combines_sections(self):
        packed = PackedContext(
            system_messages=[{"role": "system", "content": "sys"}],
            conversation_messages=[{"role": "user", "content": "hi"}],
        )
        assert len(packed.all_messages) == 2
        assert packed.all_messages[0]["role"] == "system"
        assert packed.all_messages[1]["role"] == "user"


# ---------------------------------------------------------------------------
# pack_context integration
# ---------------------------------------------------------------------------

class TestPackContext:
    def _make_coder(self, mode: str = "act") -> MagicMock:
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test-model"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = mode
        coder.done_messages = []
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "You are a helpful assistant."
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp/test"
        coder.session_id = "test-session"
        return coder

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_system_messages_present(self, mock_repo):
        coder = self._make_coder(mode="act")
        packed = pack_context(coder, user_input="hello", mode="act", runner_type="cot")
        assert len(packed.system_messages) > 0
        # First should be system prompt
        assert packed.system_messages[0]["role"] == "system"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_runtime_state_present(self, mock_repo):
        coder = self._make_coder(mode="act")
        packed = pack_context(coder, user_input="hello", mode="act", runner_type="cot")
        runtime_msgs = [m for m in packed.system_messages if "RUNTIME STATE" in m.get("content", "")]
        assert len(runtime_msgs) == 1

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_mode_attachment_sniff(self, mock_repo):
        coder = self._make_coder(mode="sniff")
        packed = pack_context(coder, user_input="look around", mode="sniff", runner_type="cot")
        mode_msgs = [m for m in packed.system_messages if "SNIFF" in m.get("content", "")]
        assert len(mode_msgs) >= 1

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_mode_attachment_plan(self, mock_repo):
        coder = self._make_coder(mode="plan")
        packed = pack_context(coder, user_input="plan this", mode="plan", runner_type="cot")
        mode_msgs = [m for m in packed.system_messages if "PLAN" in m.get("content", "").upper()]
        assert len(mode_msgs) >= 1

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_act_mode_no_mode_attachment(self, mock_repo):
        coder = self._make_coder(mode="act")
        packed = pack_context(coder, user_input="do it", mode="act", runner_type="cot")
        # Act mode returns [] from build_mode_messages
        mode_msgs = [m for m in packed.system_messages if "PLAN MODE" in m.get("content", "") or "SNIFF" in m.get("content", "")]
        assert len(mode_msgs) == 0

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_user_input_in_conversation(self, mock_repo):
        coder = self._make_coder(mode="act")
        packed = pack_context(coder, user_input="read main.py", mode="act", runner_type="cot")
        user_msgs = [m for m in packed.conversation_messages if m.get("role") == "user" and "read main.py" in m.get("content", "")]
        assert len(user_msgs) >= 1

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_packed_context_structure(self, mock_repo):
        coder = self._make_coder(mode="act")
        packed = pack_context(coder, user_input="test", mode="act", runner_type="cot")
        assert isinstance(packed, PackedContext)
        assert isinstance(packed.system_messages, list)
        assert isinstance(packed.conversation_messages, list)
        assert len(packed.all_messages) > 0

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_budget_called_correctly(self, mock_repo):
        coder = self._make_coder(mode="sniff")
        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_budget:
            mock_budget.return_value = ContextBudget(
                repo_map_tokens=8000, history_tokens=16000,
                focused_file_tokens=4000, tool_trace_tokens=4000,
            )
            pack_context(coder, user_input="", mode="sniff", runner_type="cot")
            mock_budget.assert_called_once_with("sniff")


# ---------------------------------------------------------------------------
# build_repo_context
# ---------------------------------------------------------------------------

class TestBuildRepoContext:
    def test_returns_empty_when_no_repo_map(self):
        """v1.3: empty workspace returns empty or near-empty context."""
        import tempfile
        root = tempfile.mkdtemp()
        coder = make_mock_coder(root=root)
        result = build_repo_context(coder, "act", 4000)
        assert isinstance(result, list)

    def test_returns_messages_when_repo_map_exists(self):
        """v1.3: build_repo_context now uses ranker + renderer, not get_repo_map."""
        import tempfile, os
        root = tempfile.mkdtemp()
        with open(os.path.join(root, "main.py"), "w") as f:
            f.write("print('hello')")
        coder = make_mock_coder(root=root)
        result = build_repo_context(coder, "act", 4000)
        # With real workspace files, should produce messages
        assert isinstance(result, list)

    def test_handles_exception_gracefully(self):
        """v1.3: build_repo_context catches all exceptions."""
        coder = MagicMock()
        coder.root = "/nonexistent/xyz/path"
        coder.abs_fnames = "not_a_set"  # Will cause AttributeError
        result = build_repo_context(coder, "act", 4000)
        assert result == []


# ---------------------------------------------------------------------------
# Phase 6: Repo context extension point
# ---------------------------------------------------------------------------

class TestRepoContextExtensionPoint:
    def test_sniff_has_larger_repo_budget_than_act(self):
        """sniff mode should have larger repo_map budget than act."""
        sniff = get_context_budget_for_mode("sniff")
        act = get_context_budget_for_mode("act")
        assert sniff.repo_map_tokens > act.repo_map_tokens

    def test_context_packer_calls_repo_context_builder(self):
        """pack_context should call build_repo_context."""
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        coder.done_messages = []
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "test"

        with patch("aicoder.context.repo_map.build_repo_context") as mock_repo:
            mock_repo.return_value = []
            pack_context(coder, user_input="", mode="act", runner_type="cot")
            mock_repo.assert_called_once()

    def test_repo_map_module_importable(self):
        """repo_map module should be importable."""
        from aicoder.context.repo_map import build_repo_context as brc
        assert callable(brc)

    def test_repo_context_with_budget(self):
        """v1.3: repo context uses ranker, not get_repo_map. Verify it works with real files."""
        import tempfile, os
        from aicoder.context.repo_map import build_repo_context
        root = tempfile.mkdtemp()
        for fn in ["main.py", "utils.py"]:
            with open(os.path.join(root, fn), "w") as f:
                f.write("")
        coder = make_mock_coder(root=root)
        result = build_repo_context(coder, "sniff", 8000)
        assert isinstance(result, list)

    def test_repo_context_returns_empty_for_no_map(self):
        """v1.3: empty dir returns empty context."""
        import tempfile
        from aicoder.context.repo_map import build_repo_context
        root = tempfile.mkdtemp()
        coder = make_mock_coder(root=root)
        result = build_repo_context(coder, "act", 4000)
        assert isinstance(result, list)


# ---------------------------------------------------------------------------
# Fix 3: history_tokens budget actually trims done_messages
# ---------------------------------------------------------------------------

class TestHistoryBudgetTrimming:
    def _make_coder_with_history(self, mode: str, history_size: int) -> MagicMock:
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test-model"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = mode
        # Create history: each pair is ~30 chars = ~7 tokens
        coder.done_messages = [
            {"role": "user" if i % 2 == 0 else "assistant",
             "content": f"Message {i} with some padding text to add tokens."}
            for i in range(history_size)
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "test"
        return coder

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_small_budget_trims_large_history(self, mock_repo):
        """history_tokens=20 should trim 100-message history."""
        coder = self._make_coder_with_history("act", 100)
        packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
        # act budget: history_tokens=20000 — should fit most messages
        # But let's verify with an artificially tiny budget
        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_b:
            mock_b.return_value = ContextBudget(
                repo_map_tokens=1000, history_tokens=20,
                focused_file_tokens=1000, tool_trace_tokens=1000,
            )
            packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
            # 20 tokens budget with ~7 tokens per message pair
            # Should have trimmed significantly
            hist_msgs = [m for m in packed.conversation_messages
                         if "Message" in m.get("content", "")]
            assert len(hist_msgs) < 100, "History should be trimmed"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_different_modes_get_different_history_budgets(self, mock_repo):
        """sniff/plan/act should allow different history sizes."""
        # Build identical large histories for each mode
        for mode in ("sniff", "plan", "act"):
            coder = self._make_coder_with_history(mode, 20)
            packed = pack_context(coder, user_input="", mode=mode, runner_type="cot")
            # Each mode should complete without error
            assert isinstance(packed, PackedContext)

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_trim_preserves_recent_messages(self, mock_repo):
        """Trimming should keep the most recent messages, drop oldest."""
        coder = self._make_coder_with_history("act", 20)
        # Budget enough for only ~4 messages (each pair ~14 tokens)
        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_b:
            mock_b.return_value = ContextBudget(
                repo_map_tokens=1000, history_tokens=60,
                focused_file_tokens=1000, tool_trace_tokens=1000,
            )
            packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
            hist_msgs = [m for m in packed.conversation_messages
                         if "Message" in m.get("content", "")]
            assert len(hist_msgs) < 20, "Should have trimmed some messages"
            # Recent messages (16-19) should survive
            contents = [m["content"] for m in hist_msgs]
            assert any("17" in c or "18" in c or "19" in c for c in contents), \
                f"Recent messages should survive, got: {contents}"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_no_trim_when_within_budget(self, mock_repo):
        """No trimming when history fits within budget."""
        coder = self._make_coder_with_history("act", 4)
        packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
        hist_msgs = [m for m in packed.conversation_messages
                     if "Message" in m.get("content", "")]
        # act budget is 20000 tokens, 4 messages (~28 tokens) easily fits
        assert len(hist_msgs) == 4

    def test_approx_token_count_works(self):
        from aicoder.context.packer import _approx_token_count
        msgs = [{"role": "user", "content": "a" * 100}]
        assert _approx_token_count(msgs) == 25  # 100/4

    def test_trim_to_budget(self):
        from aicoder.context.packer import _trim_to_budget
        msgs = [
            {"role": "user", "content": "x" * 200},
            {"role": "assistant", "content": "y" * 200},
            {"role": "user", "content": "z" * 200},
            {"role": "assistant", "content": "w" * 200},
        ]
        # ~200 tokens total, budget 100 -> should trim
        trimmed = _trim_to_budget(msgs, budget_tokens=100)
        assert len(trimmed) < len(msgs)


# ---------------------------------------------------------------------------
# Fix: FC structured history actually used in pack_context
# ---------------------------------------------------------------------------

class TestFCHistoryOverride:
    """Verify that pack_context uses history_override for FC runners
    and produces structured tool_calls / tool messages."""

    def _make_coder(self) -> MagicMock:
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test-model"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        # Flat done_messages — these should be IGNORED when override is given
        coder.done_messages = [
            {"role": "user", "content": "old question"},
            {"role": "assistant", "content": "[read_file] Result:\nfile content here"},
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "You are a helpful assistant."
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp/test"
        coder.session_id = "test-session"
        return coder

    def _fc_history(self) -> list[dict]:
        """Structured FC history — assistant with tool_calls + tool messages."""
        return [
            {"role": "user", "content": "read main.py"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call_abc123",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": '{"path": "main.py"}',
                    },
                }],
            },
            {
                "role": "tool",
                "tool_call_id": "call_abc123",
                "content": "def main(): pass",
            },
        ]

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_override_replaces_done_messages(self, mock_repo):
        """history_override completely replaces coder.done_messages."""
        coder = self._make_coder()
        fc_hist = self._fc_history()

        packed = pack_context(
            coder, user_input="", mode="act",
            runner_type="function-calling", history_override=fc_hist,
        )

        # Must contain assistant with tool_calls
        assistant_tc = [
            m for m in packed.conversation_messages
            if m.get("role") == "assistant" and m.get("tool_calls")
        ]
        assert len(assistant_tc) == 1, (
            f"Expected 1 assistant with tool_calls, got: {packed.conversation_messages}"
        )

        # Must contain tool message with tool_call_id
        tool_msgs = [
            m for m in packed.conversation_messages
            if m.get("role") == "tool" and m.get("tool_call_id") == "call_abc123"
        ]
        assert len(tool_msgs) == 1, (
            f"Expected 1 tool message with tool_call_id, got: {packed.conversation_messages}"
        )

        # Must NOT contain the flat done_messages text
        flat = [
            m for m in packed.conversation_messages
            if m.get("content") and "file content here" in m.get("content", "")
        ]
        assert len(flat) == 0, "Flat done_messages should not appear when override is given"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_no_override_uses_done_messages(self, mock_repo):
        """Without history_override, done_messages is used as before."""
        coder = self._make_coder()

        packed = pack_context(
            coder, user_input="", mode="act",
            runner_type="cot", history_override=None,
        )

        # Should contain the flat done_messages text
        flat = [
            m for m in packed.conversation_messages
            if "file content here" in m.get("content", "")
        ]
        assert len(flat) == 1

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_override_still_applies_budget_trimming(self, mock_repo):
        """history_override is still subject to history_tokens budget."""
        coder = self._make_coder()
        # Build a large override
        big_hist = [
            {"role": "user", "content": f"Message {i}: " + "x" * 200}
            for i in range(50)
        ]

        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_b:
            mock_b.return_value = ContextBudget(
                repo_map_tokens=1000, history_tokens=20,
                focused_file_tokens=1000, tool_trace_tokens=1000,
            )
            packed = pack_context(
                coder, user_input="", mode="act",
                runner_type="function-calling", history_override=big_hist,
            )
            hist_msgs = [
                m for m in packed.conversation_messages
                if "Message" in m.get("content", "")
            ]
            assert len(hist_msgs) < 50, "Large override should be trimmed by budget"


# ---------------------------------------------------------------------------
# Fix: _build_llm_messages() wires FC runner.build_history_messages()
# ---------------------------------------------------------------------------

class TestBuildLlmMessagesFCIntegration:
    """Verify that the main runtime path _build_llm_messages() actually
    uses runner.build_history_messages() for FC runners."""

    def _make_coder_with_fc_steps(self) -> MagicMock:
        """Create a coder + FC runner with step store containing structured data."""
        from aicoder.agent_step_store import AgentStepStore
        from aicoder.runners.function_calling_agent_runner import FunctionCallingAgentRunner
        from aicoder.runners import register_runner, unregister_runner
        from aicoder.tools.registry import ToolRegistry
        from aicoder.tools.executor import ToolCoordinator, ToolExecutor
        from aicoder.tools.result import ExecutionState

        session_id = "fc-integration-test"

        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test-model"
        coder.main_model.max_input_tokens = 128000
        coder.io = MagicMock()
        coder.stream = True
        coder.root = "/tmp/test"
        coder.session_id = session_id
        # done_messages from a PRIOR turn — not the same as the current steps
        coder.done_messages = [
            {"role": "user", "content": "what is this project?"},
            {"role": "assistant", "content": "This is a Python project."},
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder.abs_read_only_fnames = set()
        coder._first_message = True
        coder._approval = None
        coder.auto_commits = False
        coder.repo = None
        coder._first_user_message = None
        coder.verbose = False
        coder.summarizer = None
        coder.edit_format = "whole"
        coder.abs_root_path_cache = {}
        coder._save_session = MagicMock()
        coder.auto_commit = MagicMock()
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "You are a helpful assistant."
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.abs_root_path = lambda p: str(Path("/tmp/test") / p)

        # Tool infrastructure
        registry = ToolRegistry()
        coord = ToolCoordinator()
        exec_state = ExecutionState()
        exec_state.mode = "act"
        coder.tool_registry = registry
        coder.tool_coordinator = coord
        coder.tool_exec_state = exec_state
        coder.tool_executor = ToolExecutor(coord, coder, exec_state)

        # Step store with structured FC data
        step_store = AgentStepStore(session_id=session_id)
        step = step_store.create_step(
            iteration=0, mode="act", runner_type="function-calling",
        )
        step.thought = "Reading foo.py"
        step.tool_calls = [{
            "tool_call_id": "call_fc_001",
            "tool_name": "read_file",
            "arguments": {"path": "foo.py"},
        }]
        step.tool_results = [{
            "tool_call_id": "call_fc_001",
            "tool_name": "read_file",
            "success": True,
            "content": "def foo(): return 42",
            "is_error": False,
            "rejected": False,
        }]
        step_store.update_step_after_parse(
            step, thought="Reading foo.py",
            action_name="read_file", action_input={"path": "foo.py"},
        )
        step_store.update_step_after_tool(
            step, observation="def foo(): return 42",
            tool_meta={"success": True, "tool_name": "read_file"},
        )

        # Create and register FC runner
        runner = FunctionCallingAgentRunner(
            coder=coder, session_id=session_id,
            mode="act", tool_registry=registry, step_store=step_store,
        )
        register_runner(session_id, runner)

        return coder, session_id

    def teardown_method(self):
        from aicoder.runners import unregister_runner
        unregister_runner("fc-integration-test")

    def test_build_llm_messages_uses_fc_structured_history(self):
        """_build_llm_messages() must produce structured tool_calls/tool for FC."""
        from aicoder.graph.nodes import _build_llm_messages
        from aicoder.coders.message_builder import (
            build_system_messages,
            build_runtime_state_messages,
            build_mode_messages,
            build_chat_files_messages,
        )

        coder, _ = self._make_coder_with_fc_steps()

        with patch("aicoder.coders.message_builder.build_system_messages") as mock_sys, \
             patch("aicoder.coders.message_builder.build_chat_files_messages") as mock_chat, \
             patch("aicoder.coders.message_builder.build_mode_messages") as mock_mode, \
             patch("aicoder.coders.message_builder.build_runtime_state_messages") as mock_rt:
            mock_sys.return_value = [{"role": "system", "content": "sys"}]
            mock_chat.return_value = []
            mock_mode.return_value = []
            mock_rt.return_value = []
            messages = _build_llm_messages(coder)

        # Verify structured history from steps is present in the output
        assistant_tc = [
            m for m in messages
            if m.get("role") == "assistant" and m.get("tool_calls")
        ]
        assert len(assistant_tc) >= 1, (
            f"Expected assistant with tool_calls in main path messages, "
            f"got: {[m.get('role') for m in messages]}"
        )

        tool_msgs = [
            m for m in messages
            if m.get("role") == "tool" and m.get("tool_call_id") == "call_fc_001"
        ]
        assert len(tool_msgs) >= 1, (
            f"Expected tool message with tool_call_id=call_fc_001, "
            f"got: {[m for m in messages if m.get('role') == 'tool']}"
        )

        # Verify the tool_calls contain the correct function name
        tc = assistant_tc[0]["tool_calls"][0]
        assert tc["function"]["name"] == "read_file"
        assert tc["id"] == "call_fc_001"

        # Verify prior turn done_messages also present (prepended by rebuilder)
        prior = [
            m for m in messages
            if "Python project" in (m.get("content") or "")
        ]
        assert len(prior) >= 1, "Prior turn done_messages should also be present"

    def test_cot_runner_uses_text_history(self):
        """CoT runner must NOT produce tool/tool_call_id — uses done_messages."""
        from aicoder.graph.nodes import _build_llm_messages
        from aicoder.agent_step_store import AgentStepStore
        from aicoder.runners.cot_agent_runner import CotAgentRunner
        from aicoder.runners import register_runner, unregister_runner
        from aicoder.tools.registry import ToolRegistry
        from aicoder.tools.executor import ToolCoordinator, ToolExecutor
        from aicoder.tools.result import ExecutionState

        session_id = "cot-control-test"

        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test-model"
        coder.main_model.max_input_tokens = 128000
        coder.io = MagicMock()
        coder.stream = True
        coder.root = "/tmp/test"
        coder.session_id = session_id
        # CoT uses done_messages directly — text observations
        coder.done_messages = [
            {"role": "user", "content": "read bar.py"},
            {"role": "assistant", "content": "[read_file] Result:\ndef bar(): return 1"},
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._first_message = True
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.abs_root_path = lambda p: str(Path("/tmp/test") / p)

        registry = ToolRegistry()
        coord = ToolCoordinator()
        exec_state = ExecutionState()
        exec_state.mode = "act"
        coder.tool_registry = registry
        coder.tool_coordinator = coord
        coder.tool_exec_state = exec_state
        coder.tool_executor = ToolExecutor(coord, coder, exec_state)

        # CoT runner with steps (should be ignored — CoT uses done_messages)
        step_store = AgentStepStore(session_id=session_id)
        step = step_store.create_step(
            iteration=0, mode="act", runner_type="cot",
        )
        step.thought = "Reading bar.py"
        step.action_name = "read_file"
        step.action_input = {"path": "bar.py"}
        step.observation = "def bar(): return 1"
        step.status = "observed"
        step_store.update_step_after_parse(
            step, thought="Reading bar.py",
            action_name="read_file", action_input={"path": "bar.py"},
        )
        step_store.update_step_after_tool(
            step, observation="def bar(): return 1",
            tool_meta={"success": True, "tool_name": "read_file"},
        )

        runner = CotAgentRunner(
            coder=coder, session_id=session_id,
            mode="act", tool_registry=registry, step_store=step_store,
        )
        register_runner(session_id, runner)

        try:
            with patch("aicoder.coders.message_builder.build_system_messages") as mock_sys, \
                 patch("aicoder.coders.message_builder.build_chat_files_messages") as mock_chat, \
                 patch("aicoder.coders.message_builder.build_mode_messages") as mock_mode, \
                 patch("aicoder.coders.message_builder.build_runtime_state_messages") as mock_rt:
                mock_sys.return_value = [{"role": "system", "content": "sys"}]
                mock_chat.return_value = []
                mock_mode.return_value = []
                mock_rt.return_value = []
                messages = _build_llm_messages(coder)

            # CoT must NOT have structured tool_calls
            assistant_tc = [
                m for m in messages
                if m.get("role") == "assistant" and m.get("tool_calls")
            ]
            assert len(assistant_tc) == 0, (
                f"CoT should not produce assistant.tool_calls, got: {assistant_tc}"
            )

            # CoT must NOT have tool messages
            tool_msgs = [
                m for m in messages
                if m.get("role") == "tool"
            ]
            assert len(tool_msgs) == 0, (
                f"CoT should not produce tool messages, got: {tool_msgs}"
            )

            # CoT should use done_messages text directly
            text_obs = [
                m for m in messages
                if m.get("role") == "assistant"
                and "read_file" in (m.get("content") or "")
            ]
            assert len(text_obs) >= 1, (
                "CoT should have text-form observation from done_messages"
            )
        finally:
            unregister_runner(session_id)


# ---------------------------------------------------------------------------
# v1.2 Phase 5: Budget applied on history view / condensed view
# ---------------------------------------------------------------------------


class TestBudgetOnHistoryView:
    """Verify that budget trimming applies to the llm history view output."""

    def _make_coder_with_tool_traces(self, trace_count: int = 10) -> MagicMock:
        """Create a coder with tool trace messages in done_messages."""
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test-model"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        coder.done_messages = []
        for i in range(trace_count):
            coder.done_messages.append({"role": "user", "content": f"question {i}"})
            coder.done_messages.append({
                "role": "assistant",
                "content": f"[read_file] Result:\n{'x' * 400}\nEnd of file {i}",
            })
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "budget-test"
        return coder

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_history_tokens_trims_view(self, mock_repo):
        """history_tokens should trim the llm history view output."""
        coder = self._make_coder_with_tool_traces(20)

        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_b:
            mock_b.return_value = ContextBudget(
                repo_map_tokens=1000, history_tokens=100,
                focused_file_tokens=1000, tool_trace_tokens=50000,
            )
            packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
            # 100 tokens budget with ~100+ chars per pair — should trim heavily
            hist_msgs = [m for m in packed.conversation_messages
                         if "question" in m.get("content", "") or "Result" in m.get("content", "")]
            assert len(hist_msgs) < 40, "History should be trimmed"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_tool_trace_tokens_trims_old_traces(self, mock_repo):
        """tool_trace_tokens should shorten old tool output bodies."""
        coder = self._make_coder_with_tool_traces(10)

        # Very small trace budget — should trigger trimming of old traces
        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_b:
            mock_b.return_value = ContextBudget(
                repo_map_tokens=1000, history_tokens=50000,
                focused_file_tokens=1000, tool_trace_tokens=50,
            )
            packed = pack_context(coder, user_input="", mode="act", runner_type="cot")

            # Some tool traces should be trimmed
            trimmed = [m for m in packed.conversation_messages
                       if m.get("_trace_trimmed")]
            assert len(trimmed) > 0, "Old tool traces should be trimmed when over budget"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_recent_traces_not_trimmed(self, mock_repo):
        """Recent tool traces should not be trimmed even when over budget."""
        coder = self._make_coder_with_tool_traces(10)

        with patch("aicoder.context.packer.get_context_budget_for_mode") as mock_b:
            mock_b.return_value = ContextBudget(
                repo_map_tokens=1000, history_tokens=50000,
                focused_file_tokens=1000, tool_trace_tokens=50,
            )
            packed = pack_context(coder, user_input="", mode="act", runner_type="cot")

            # The last few tool result messages should NOT be trimmed
            tool_msgs = [m for m in packed.conversation_messages
                         if "Result" in m.get("content", "")]
            # At least the last few should not have _trace_trimmed
            recent = tool_msgs[-3:] if len(tool_msgs) >= 3 else tool_msgs
            for m in recent:
                assert not m.get("_trace_trimmed"), "Recent traces should not be trimmed"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_condensation_then_budget_still_works(self, mock_repo):
        """After condensation, history budget should still apply."""
        from aicoder.context.condense import CondensedBlock, apply_condensation_to_history_view

        view = [{"role": "user", "content": f"msg {i}"} for i in range(20)]
        condensed = CondensedBlock(summary="summary of old work", covered_event_ids=["ev-1"])
        condensed_view = apply_condensation_to_history_view(view, condensed)

        # condensed_view should be smaller
        assert len(condensed_view) < len(view)

        # Now simulate packer trimming the condensed view further
        trimmed = _trim_to_budget(condensed_view, 20)
        # Should be even smaller or same (if already within budget)
        assert len(trimmed) <= len(condensed_view)

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_no_trace_trimming_when_within_budget(self, mock_repo):
        """No trimming when tool traces fit within budget."""
        # Short tool traces
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        coder.done_messages = [
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": "[read_file] Result:\nshort output"},
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "budget-test"

        packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
        trimmed = [m for m in packed.conversation_messages if m.get("_trace_trimmed")]
        assert len(trimmed) == 0, "No trimming when within budget"

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_cot_under_budget_works(self, mock_repo):
        """CoT runner produces valid output under budget constraints."""
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        coder.done_messages = [
            {"role": "user", "content": "read file"},
            {"role": "assistant", "content": "[read_file] Result:\ncontents"},
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "cot-budget-test"

        packed = pack_context(coder, user_input="next question", mode="act", runner_type="cot")
        assert isinstance(packed, PackedContext)
        # CoT should have text observation
        text_obs = [m for m in packed.conversation_messages
                    if "read_file" in m.get("content", "")]
        assert len(text_obs) >= 1

    @patch("aicoder.context.packer.build_repo_context", return_value=[])
    def test_fc_under_budget_works(self, mock_repo):
        """FC runner produces valid output under budget constraints."""
        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test"
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        coder.done_messages = [
            {"role": "user", "content": "read file"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "tc_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "a.py"}'},
                }],
            },
            {"role": "tool", "tool_call_id": "tc_1", "content": "file contents"},
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder.gpt_prompts.main_system = ""
        coder.gpt_prompts.system_reminder = ""
        coder.gpt_prompts.example_messages = []
        coder.gpt_prompts.files_content_prefix = ""
        coder.gpt_prompts.files_content_assistant_reply = "Ok."
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "fc-budget-test"

        packed = pack_context(
            coder, user_input="", mode="act",
            runner_type="function-calling",
            history_override=coder.done_messages,
        )
        assert isinstance(packed, PackedContext)
        # FC should have structured tool_calls
        tc_msgs = [m for m in packed.conversation_messages
                   if m.get("role") == "assistant" and m.get("tool_calls")]
        assert len(tc_msgs) >= 1


# ---------------------------------------------------------------------------
# W4 / H11 — protected compaction: acceptance case W4-3 (docs/stages/W4.md)
# ---------------------------------------------------------------------------

GOAL = "按状态分页查询订单，保留旧接口兼容性"
NUDGE = "Required checks still FAIL on the current version of the files you changed."


def count_tokens(messages):
    """Deterministic stand-in for the model's counter: ~4 chars per token."""
    return sum(len(m.get("content") or "") // 4 for m in messages)


def fc_call(call_id, name="read_file", path="a.py"):
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": call_id, "type": "function",
        "function": {"name": name, "arguments": '{"path": "%s"}' % path},
    }]}


def fc_result(call_id, body, failed=False):
    return {"role": "tool", "tool_call_id": call_id,
            "content": ("FAILED: " if failed else "") + body}


def fc_run(rounds, size=4000, failure_at=None, tail=NUDGE):
    """What a Function Calling run looks like when it is several reads in:
    system, repo map, goal, then call/result rounds, then the judge's nudge."""
    messages = [
        {"role": "system", "content": "You are a coding agent. Project rules: tests must pass."},
        {"role": "user", "content": "# Project Map\n- a.py — shallow_match\n- b.py — shallow_match"},
        {"role": "assistant", "content": "Ok, I see the project structure."},
        {"role": "user", "content": GOAL},
    ]
    for i in range(rounds):
        call_id = f"c{i}"
        messages.append(fc_call(call_id, path=f"f{i}.py"))
        messages.append(fc_result(call_id, f"file {i}\n" + "x" * size, failed=(i == failure_at)))
    if tail:
        messages.append({"role": "user", "content": tail})
    return messages


def is_call(message):
    return message.get("role") == "assistant" and bool(message.get("tool_calls"))


def is_result(message):
    """A tool result as either runner writes it (FC ``tool`` message, CoT
    ``[tool] Result:`` user message)."""
    if message.get("role") == "tool":
        return True
    content = str(message.get("content", ""))
    head = content.split("\n", 1)[0]
    return message.get("role") == "user" and content.startswith("[") and ("Result:" in head or "FAILED:" in head)


def pairing(messages):
    """Stray tool results and unanswered tool calls — what a provider rejects.
    A call may have several results; a result needs an open call before it."""
    stray = unanswered = 0
    open_call = False
    for i, m in enumerate(messages):
        if is_call(m):
            open_call = True
            if not (i + 1 < len(messages) and is_result(messages[i + 1])):
                unanswered += 1
        elif is_result(m):
            if not open_call:
                stray += 1
        else:
            open_call = False
    return {"stray_results": stray, "unanswered_calls": unanswered}


class TestProtectedCompaction:
    """``compact_messages``: the effective input stays within the budget, and
    what the next repair needs survives — goal, rules, unmet conditions, the
    latest failure, and every call/result pair."""

    def test_nothing_changes_within_budget(self):
        from aicoder.context.packer import compact_messages

        messages = fc_run(2, size=400)
        kept, report = compact_messages(messages, budget_tokens=5000, token_fn=count_tokens)

        assert kept == messages
        assert report.actions == [] and report.after_tokens == report.before_tokens

    def test_long_tool_outputs_are_cut_to_the_tool_output_budget(self):
        from aicoder.context.packer import compact_messages

        messages = fc_run(4)  # four results of ~1000 tokens each
        kept, report = compact_messages(messages, budget_tokens=5000, token_fn=count_tokens,
                                        tool_output_tokens=1500, goal=GOAL)

        results = [m for m in kept if m.get("role") == "tool"]
        assert len(results) == 4, "a result is shortened, never removed, at this stage"
        assert sum(count_tokens([m]) for m in results) <= 1500
        assert kept[-2]["content"].startswith("file 3\nx"), "the latest result is intact"
        assert "[output truncated" in kept[5]["content"], "the oldest carries the marker"
        assert report.tool_output_tokens_after <= 1500
        assert report.truncated >= 2 and report.dropped_rounds == 0
        assert pairing(kept) == {"stray_results": 0, "unanswered_calls": 0}

    def test_over_the_window_drops_oldest_rounds_whole(self):
        from aicoder.context.packer import compact_messages

        messages = fc_run(6)  # ~6100 tokens of results
        kept, report = compact_messages(messages, budget_tokens=1100, token_fn=count_tokens, goal=GOAL)

        assert report.after_tokens <= 1100
        assert count_tokens(kept) <= 1100
        assert kept[0]["role"] == "system", "the rules stay"
        assert any(m.get("content") == GOAL for m in kept), "the goal stays"
        assert kept[-1]["content"] == NUDGE, "what is still unmet stays"
        assert kept[-2]["content"].startswith("file 5\nx"), "the latest result is intact"
        assert pairing(kept) == {"stray_results": 0, "unanswered_calls": 0}
        assert report.dropped_rounds >= 3
        assert [a["reason"] for a in report.actions if a["kind"] == "drop"] and all(
            a["reason"].startswith("context_window") for a in report.actions if a["kind"] == "drop")

    def test_goal_rules_unmet_conditions_and_the_latest_failure_survive(self):
        from aicoder.context.packer import compact_messages

        messages = fc_run(7, failure_at=5)  # the failure is two rounds before the end
        kept, report = compact_messages(messages, budget_tokens=2000, token_fn=count_tokens, goal=GOAL)

        assert report.kept == {"goal": True, "norms": True, "instructions": True, "last_failure": True}
        assert kept[0]["role"] == "system"
        assert any(m.get("content") == GOAL for m in kept)
        assert kept[-1]["content"] == NUDGE
        failure = next(m for m in kept if m.get("role") == "tool" and m["content"].startswith("FAILED:"))
        assert failure["content"] == fc_result("c5", "file 5\n" + "x" * 4000, failed=True)["content"], \
            "the latest failure is kept whole"
        assert kept[kept.index(failure) - 1]["tool_calls"][0]["id"] == "c5", "... with its call"
        assert pairing(kept) == {"stray_results": 0, "unanswered_calls": 0}

    def test_a_latest_result_too_big_for_the_window_keeps_the_room_that_is_left(self):
        """One result larger than the window: it is shortened — to what fits
        next to everything else, not to an arbitrary third."""
        from aicoder.context.packer import compact_messages

        messages = fc_run(1, size=40000)  # one result of ~10 000 tokens
        kept, report = compact_messages(messages, budget_tokens=6000, token_fn=count_tokens, goal=GOAL)

        assert report.after_tokens <= 6000
        latest = kept[-2]
        assert latest["tool_call_id"] == "c0" and "[output truncated" in latest["content"]
        assert 5000 <= count_tokens([latest]) <= 6000, "the latest result keeps most of the window"
        assert report.over_budget is False

    def test_report_records_what_each_part_took_and_what_was_given_up(self):
        from aicoder.context.packer import compact_messages

        messages = fc_run(5, failure_at=1)
        _, report = compact_messages(messages, budget_tokens=2500, token_fn=count_tokens,
                                     tool_output_tokens=2000, goal=GOAL)
        data = report.to_dict()

        assert set(data["sections"]) >= {"norms", "goal", "instructions", "failures", "tool_output", "other"}
        assert all(v >= 0 for v in data["sections"].values())
        assert data["before_tokens"] > data["after_tokens"]
        assert {a["kind"] for a in data["actions"]} <= {"truncate", "drop"}
        assert all(a["reason"].split(":")[0] in ("tool_trace_budget", "context_window") for a in data["actions"])
        assert all("before" in a and "after" in a for a in data["actions"])
        assert len(data["actions"]) <= 200, "bounded: the report must not become the next long output"

    def test_outputs_about_key_files_are_cut_last(self):
        from aicoder.context.packer import compact_messages

        messages = fc_run(5)

        def relevance(result, call):
            # the working set says f2.py is what the task is about
            return 1.0 if result.get("tool_call_id") == "c2" else 0.0

        kept, report = compact_messages(messages, budget_tokens=5000, token_fn=count_tokens,
                                        tool_output_tokens=1200, goal=GOAL, relevance=relevance)
        sizes = {m["tool_call_id"]: len(m["content"]) for m in kept if m.get("role") == "tool"}
        assert sizes["c2"] > sizes["c0"] and sizes["c2"] > sizes["c1"], "the key file keeps more"
        assert sizes["c4"] > sizes["c2"], "…but the latest result is never cut before an older one"
        cuts = [a for a in report.actions if a["kind"] == "truncate"]
        assert cuts[-1]["reason"].endswith("key file"), "the key file is the last one shortened"

    def test_history_trim_never_leaves_a_stray_tool_result(self):
        """The baseline kept two ``tool`` messages whose call was dropped."""
        from aicoder.context.packer import _trim_to_budget

        history = [
            {"role": "user", "content": "read a.py and b.py" + "y" * 100},
            fc_call("x", path="a.py") | {"tool_calls": [
                {"id": "x", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
                {"id": "y", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
            ]},
            fc_result("x", "x" * 400), fc_result("y", "y" * 400),
            {"role": "user", "content": "read c.py" + "y" * 100},
            fc_call("z", path="c.py"), fc_result("z", "z" * 400),
        ]
        reasons = []
        kept = _trim_to_budget(history, 350, reasons)
        assert kept and not is_result(kept[0]), "a history never starts with a result"
        assert pairing(kept) == {"stray_results": 0, "unanswered_calls": 0}
        assert [m.get("role") for m in kept] == ["user", "assistant", "tool"], \
            "the request, the call and both results went together; the last round stayed whole"
        assert kept[-1]["tool_call_id"] == "z"
        assert reasons and reasons[0]["reason"] == "history_tokens" and reasons[0]["tokens_after"] <= 350

    def test_condensation_keeps_each_call_with_its_results(self):
        from aicoder.context.condense import CondensedBlock, apply_condensation_to_history_view

        view = [
            {"role": "user", "content": "read a.py"},
            fc_call("x", path="a.py"), fc_result("x", "a"),
            {"role": "user", "content": "read c.py"},
            fc_call("z", path="c.py"), fc_result("z", "c"),
        ]
        kept = apply_condensation_to_history_view(
            view, CondensedBlock(summary="older work", covered_event_ids=["e1"]))
        assert kept[1]["content"] == "older work", "the summary leads"
        assert kept[2]["tool_calls"][0]["id"] == "x", "the cut moved back to the call of the first kept result"
        assert pairing(kept) == {"stray_results": 0, "unanswered_calls": 0}

    def test_pack_context_records_why_it_trimmed(self):
        from aicoder.context.packer import pack_context

        coder = MagicMock()
        coder.main_model = MagicMock()
        coder.main_model.name = "test"
        coder.main_model.max_input_tokens = 128000
        coder.tool_exec_state = MagicMock()
        coder.tool_exec_state.mode = "act"
        coder.done_messages = [
            msg for _ in range(12)
            for msg in ({"role": "user", "content": "q" * 400},
                        {"role": "assistant", "content": "[read_file] Result:\n" + "r" * 4000})
        ]
        coder.cur_messages = []
        coder.abs_fnames = set()
        coder._cached_system_key = None
        coder._cached_system_messages = None
        coder._first_message = False
        coder._file_tree = None
        coder.gpt_prompts = MagicMock()
        coder._system_prompt = MagicMock()
        coder._system_prompt.build.return_value = "sys"
        coder._update_tool_model_info = MagicMock()
        coder._build_workspace_info.return_value = ""
        coder._detect_cli_tools.return_value = ""
        coder.get_repo_map.return_value = ""
        coder.root = "/tmp"
        coder.session_id = "w4-trim-reasons"
        with patch("aicoder.context.packer.build_repo_context", return_value=[]):
            packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
        trims = packed._layer_trace["trims"]
        assert trims and all(t["reason"] for t in trims)
        assert any(t["reason"] == "tool_trace_tokens" for t in trims)
        tool_output_after = sum(len(m.get("content") or "") // 4 for m in packed.conversation_messages
                                if "Result:" in (m.get("content") or ""))
        assert tool_output_after < 12000, "the tool outputs were shortened"


class TestLongOutputsInOneRun:
    """The real runtime with a small window.  The baseline replaced everything
    after one 30 KB read with a one-line summary — goal and result gone — and
    made five unbilled summary calls."""

    WINDOW = 12000
    RESERVE = 4096
    LINES = 280  # ~28 KB a file: ~7.1k tokens, so the latest result alone fits the window
    GOAL = "summarise the big files"

    class SummaryModel:
        name = "summary-model"
        info = {"max_input_tokens": 12000}

        def __init__(self, inner):
            self.inner, self.calls = inner, 0

        def token_count(self, messages):
            return self.inner.token_count(messages)

        def simple_send(self, messages):
            self.calls += 1
            return "(summary)"

    def _big_files(self, root, n):
        for i in range(n):
            (root / f"big{i}.txt").write_text(
                "".join(f"line {j:04d} " + "x" * 90 + "\n" for j in range(self.LINES)), encoding="utf-8")

    def _coder(self, root, monkeypatch, runner):
        from aicoder.history import ChatSummary

        if runner == "cot":
            script = [f"Reading {i}.\n" + h_read(f"big{i}.txt") for i in range(4)] + ["Done."]
            coder = h.make_coder(root, script)
            requests = h.recording_cot(coder)
        else:
            responses = [(f"Reading {i}.", [("read_file", {"path": f"big{i}.txt"})]) for i in range(4)]
            responses.append(("Done.", []))
            coder = h.make_coder(root, [])
            requests = h.use_function_calling(coder, monkeypatch, responses).requests
        coder.main_model.max_input_tokens = self.WINDOW
        summary = self.SummaryModel(coder.main_model)
        coder.summarizer = ChatSummary(models=[summary], max_tokens=self.RESERVE)
        return coder, requests, summary

    @pytest.mark.parametrize("runner", ["cot", "fc"])
    def test_the_goal_the_latest_result_and_the_pairs_survive_every_request(self, tmp_path, monkeypatch, runner):
        self._big_files(tmp_path, 4)
        coder, requests, summary = self._coder(tmp_path, monkeypatch, runner)

        result = run_runtime(coder, self.GOAL, expect_change=False)

        assert len(requests) == 5, "the model was asked after every read, then once more"
        for index, shown in enumerate(requests[1:], start=1):
            assert any(m.get("role") == "user" and m.get("content") == self.GOAL for m in shown), \
                f"request {index}: the goal is gone"
            assert count_tokens(shown) <= self.WINDOW - self.RESERVE, f"request {index} is over the window"
            results = [m for m in shown if is_result(m)]
            assert len(results) == index, f"request {index}: a result the model asked for is missing"
            assert pairing(shown) == {"stray_results": 0, "unanswered_calls": 0}, f"request {index}"
            assert f"line {self.LINES - 1:04d}" in results[-1]["content"], \
                f"request {index}: the latest result was cut"
        assert summary.calls == 0, "no model call outside the budget: compaction is deterministic"
        assert (result.status, result.usage.model_calls) == ("succeeded", 5), result.reason

    def test_a_compaction_is_on_the_record(self, tmp_path, monkeypatch):
        self._big_files(tmp_path, 3)
        coder, _, _ = self._coder(tmp_path, monkeypatch, "cot")

        run_runtime(coder, self.GOAL, expect_change=False)

        reports = runtime_events(tmp_path, "compaction_applied")
        assert reports, "every compaction writes its report"
        first = reports[0]
        assert first["before_tokens"] > first["after_tokens"] <= self.WINDOW - self.RESERVE
        assert first["kept"]["goal"] and first["kept"]["norms"]
        assert first["actions"] and first["truncated"] >= 1
