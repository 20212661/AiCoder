"""Tests for prompt-cache support — cache_control markers and usage fields."""
from types import SimpleNamespace

from aicoder.cache_control import apply_cache_control, supports_cache_control
from aicoder.observability.trace import summarize
from aicoder.observability.usage import extract_cache_usage


class TestSupports:
    def test_anthropic_detected(self):
        assert supports_cache_control("anthropic/claude-sonnet-4")
        assert supports_cache_control("claude-3-5-sonnet")

    def test_others_not(self):
        assert not supports_cache_control("deepseek/deepseek-chat")
        assert not supports_cache_control("openai/gpt-4o")
        assert not supports_cache_control("")


class TestApplyCacheControl:
    MESSAGES = [
        {"role": "system", "content": "base prompt"},
        {"role": "system", "content": "instructions"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "next question"},
    ]

    def test_non_anthropic_untouched(self):
        out = apply_cache_control(self.MESSAGES, "deepseek/deepseek-chat")
        assert out == self.MESSAGES
        assert out is self.MESSAGES  # no copy needed for pass-through

    def test_anthropic_marks_last_system_and_last_message(self):
        out = apply_cache_control(self.MESSAGES, "anthropic/claude-sonnet-4")
        # only the LAST system message needs the block form + marker
        assert out[0]["content"] == "base prompt"
        assert out[1]["content"] == [
            {"type": "text", "text": "instructions", "cache_control": {"type": "ephemeral"}}
        ]
        # final message marked
        assert out[-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
        assert out[-1]["content"][-1]["text"] == "next question"
        # middle messages untouched (string content preserved)
        assert out[2]["content"] == "hi"

    def test_input_not_mutated(self):
        original = [dict(m) for m in self.MESSAGES]
        apply_cache_control(self.MESSAGES, "anthropic/claude-sonnet-4")
        assert self.MESSAGES == original

    def test_empty_messages(self):
        assert apply_cache_control([], "anthropic/claude") == []


class TestCacheUsageExtraction:
    def test_anthropic_style_fields(self):
        usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=10,
            cache_read_input_tokens=2048,
            cache_creation_input_tokens=64,
        )
        resp = SimpleNamespace(usage=usage)
        assert extract_cache_usage(resp) == (2048, 64)

    def test_deepseek_style_fields(self):
        usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=10,
            prompt_cache_hit_tokens=1500,
            prompt_cache_miss_tokens=100,
        )
        assert extract_cache_usage(SimpleNamespace(usage=usage)) == (1500, 100)

    def test_missing_usage(self):
        assert extract_cache_usage(SimpleNamespace()) == (0, 0)


class TestTraceCacheDisplay:
    def test_summary_aggregates_cache_read(self):
        events = [
            {"iteration": 0, "kind": "model_call",
             "payload": {"model": "m", "input_tokens": 100, "output_tokens": 20,
                         "duration_ms": 10, "cache_read_tokens": 2048}},
            {"iteration": 0, "kind": "model_call",
             "payload": {"model": "m", "input_tokens": 100, "output_tokens": 20,
                         "duration_ms": 10, "cache_read_tokens": 1024}},
        ]
        s = summarize(events)
        assert s.cache_read_tokens == 3072
