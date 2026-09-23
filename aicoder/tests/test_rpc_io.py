from queue import Queue
from unittest.mock import MagicMock

from aicoder.rpc_io import JsonRpcIO


class _FakeQueue:
    def __init__(self, return_value):
        self.return_value = return_value
        self.calls = []

    def get(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.return_value


def test_get_input_blocks_without_idle_timeout():
    io = JsonRpcIO()
    fake_queue = _FakeQueue("hello from tui")
    io._input_queue = fake_queue
    io._notify = MagicMock()

    result = io.get_input(
        root="D:/CodingProject/aiCoder",
        inchat_files=[],
        addable_files=[],
        commands=["/help"],
        read_only_fnames=[],
    )

    assert result == "hello from tui"
    assert fake_queue.calls == [((), {})]
    io._notify.assert_called_once()


def test_get_input_returns_queued_command_immediately():
    io = JsonRpcIO()
    io._input_queue = Queue()
    io._input_queue.put("/quit")
    io._notify = MagicMock()

    result = io.get_input(
        root="D:/CodingProject/aiCoder",
        inchat_files=[],
        addable_files=[],
        commands=["/quit"],
        read_only_fnames=[],
    )

    assert result == "/quit"
    io._notify.assert_called_once()


def test_tool_call_notifications_carry_paired_call_ids():
    """started/finished must carry the same call_id so the TUI can pair
    concurrent same-name tool calls exactly (stack pairs sequentially)."""
    from aicoder.tools.result import ToolResult

    io = JsonRpcIO()
    io._notify = MagicMock()

    io.tool_call_started("read_file", {"path": "a.py"})
    first_id = io._notify.call_args[0][1]["call_id"]
    io.tool_call_finished(ToolResult.ok("read_file", "content"), {"path": "a.py"})
    assert io._notify.call_args[0][1]["call_id"] == first_id

    io.tool_call_started("read_file", {"path": "b.py"})
    second_id = io._notify.call_args[0][1]["call_id"]
    io.tool_call_finished(ToolResult.ok("read_file", "content2"), {"path": "b.py"})
    assert io._notify.call_args[0][1]["call_id"] == second_id

    assert second_id != first_id
    assert io._active_tool_calls == []


def test_explicit_call_id_passthrough():
    """Graph-layer tool_call_id (FC provider id / CoT tc_N) must reach the
    notification verbatim for cross-layer trace joins."""
    from aicoder.tools.result import ToolResult

    io = JsonRpcIO()
    io._notify = MagicMock()

    io.tool_call_started("read_file", {"path": "a.py"}, call_id="call_provider_42")
    assert io._notify.call_args[0][1]["call_id"] == "call_provider_42"

    io.tool_call_finished(ToolResult.ok("read_file", "ok"), {"path": "a.py"})
    assert io._notify.call_args[0][1]["call_id"] == "call_provider_42"


def test_executor_forwards_tool_call_id():
    """ToolExecutor passes ToolCall.id through to the structured IO channel."""
    from types import SimpleNamespace

    from aicoder.tools.executor import ToolCoordinator, ToolExecutor
    from aicoder.tools.handlers.find_symbol_handler import FindSymbolHandler
    from aicoder.tools.result import ToolCall

    coord = ToolCoordinator()
    coord.register(FindSymbolHandler())
    sent = []
    io = SimpleNamespace(
        tool_call_started=lambda name, params, call_id=None: sent.append(("start", name, call_id)),
        tool_call_finished=lambda result, params=None: sent.append(("finish",)),
        tool_output=lambda *a, **k: None,
        tool_error=lambda *a, **k: None,
    )
    coder = SimpleNamespace(io=io, root=".", _symbol_index=None)
    executor = ToolExecutor(coord, coder)

    executor.execute(
        ToolCall(name="find_symbol", params={"name": "x"}, id="tc_unified_7"),
        skip_permission=True,
    )

    starts = [s for s in sent if s[0] == "start"]
    assert starts and starts[0][2] == "tc_unified_7"
