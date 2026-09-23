"""Tests for FC runner streaming — delta accumulation without network."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def _chunk(content=None, reasoning=None, tool_calls=None, usage=None):
    delta = SimpleNamespace(content=content, reasoning_content=reasoning,
                            tool_calls=tool_calls or [])
    choice = SimpleNamespace(delta=delta, finish_reason=None)
    return SimpleNamespace(choices=[choice], usage=usage)


def _usage_chunk(prompt=100, completion=20, hit=0, miss=0):
    usage = SimpleNamespace(
        prompt_tokens=prompt, completion_tokens=completion,
        prompt_cache_hit_tokens=hit, prompt_cache_miss_tokens=miss,
    )
    return SimpleNamespace(choices=[], usage=usage)


def _tool_delta(idx, tc_id=None, name=None, arguments=None):
    fn = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=idx, id=tc_id, function=fn)


def make_runner(tmp_path):
    from aicoder.agent_step_store import AgentStepStore
    from aicoder.runners.function_calling_agent_runner import FunctionCallingAgentRunner

    coder = MagicMock()
    coder.root = str(tmp_path)
    coder.stream = True
    coder.io = MagicMock()
    step_store = AgentStepStore(session_id="test-fc-stream")
    runner = FunctionCallingAgentRunner(
        coder=coder, session_id="test-fc-stream", mode="act",
        tool_registry={}, step_store=step_store,
    )
    return runner


class TestStreamAccumulation:
    def test_content_reasoning_and_tool_calls_accumulated(self, tmp_path, monkeypatch):
        import litellm

        runner = make_runner(tmp_path)
        printed = []

        def fake_print(text):
            printed.append(text)

        runner.coder.io.print_streaming = fake_print

        chunks = [
            _chunk(reasoning="thinking..."),
            _chunk(content="Hel"),
            _chunk(content="lo"),
            _chunk(tool_calls=[_tool_delta(0, tc_id="call_1", name="read_file")]),
            _chunk(tool_calls=[_tool_delta(0, arguments='{"path": "a')]),
            _chunk(tool_calls=[_tool_delta(0, arguments='.py"}')]),
            _chunk(tool_calls=[_tool_delta(1, tc_id="call_2", name="list_files")]),
            _usage_chunk(prompt=500, completion=42, hit=300, miss=200),
        ]
        monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))

        content, tool_calls = runner._call_llm_with_tools(
            [{"role": "user", "content": "hi"}], None
        )

        assert content == "Hello"
        assert tool_calls == [
            {"id": "call_1", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
            {"id": "call_2", "function": {"name": "list_files", "arguments": ""}},
        ]
        # reasoning streamed before content
        assert printed[0] == "thinking..."
        assert "Hel" in printed and "lo" in printed

        stats = runner._last_model_stats
        assert stats.input_tokens == 500
        assert stats.output_tokens == 42
        assert stats.cache_read_tokens == 300
        assert stats.cache_write_tokens == 200
        assert not stats.estimated

    def test_usage_missing_marks_estimated(self, tmp_path, monkeypatch):
        import litellm

        runner = make_runner(tmp_path)
        chunks = [_chunk(content="hi")]
        monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))

        content, tool_calls = runner._call_llm_with_tools(
            [{"role": "user", "content": "hi"}], None
        )
        assert content == "hi"
        assert tool_calls is None
        assert runner._last_model_stats.estimated

    def test_stale_usage_not_leaked_between_calls(self, tmp_path, monkeypatch):
        import litellm

        runner = make_runner(tmp_path)
        with_usage = [_chunk(content="a"), _usage_chunk(prompt=10, completion=1)]
        no_usage = [_chunk(content="b")]
        monkeypatch.setattr(litellm, "completion", lambda **kw: iter(with_usage))
        runner._call_llm_with_tools([{"role": "user", "content": "1"}], None)
        first = runner._last_model_stats
        assert first.input_tokens == 10 and not first.estimated

        monkeypatch.setattr(litellm, "completion", lambda **kw: iter(no_usage))
        runner._call_llm_with_tools([{"role": "user", "content": "2"}], None)

        stats = runner._last_model_stats
        # No usage this call: estimated from request size (never the stale 10)
        assert stats.input_tokens != 10
        assert stats.estimated

    def test_stream_flag_forwarded(self, tmp_path, monkeypatch):
        import litellm

        runner = make_runner(tmp_path)
        seen = {}

        def fake_completion(**kw):
            seen.update(kw)
            return iter([_chunk(content="x")])

        monkeypatch.setattr(litellm, "completion", fake_completion)
        runner._call_llm_with_tools([{"role": "user", "content": "hi"}], None)
        assert seen["stream"] is True
