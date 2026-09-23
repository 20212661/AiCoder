"""Tests for observability — usage capture and trace rendering."""
import json
from types import SimpleNamespace

from aicoder.observability.trace import (
    list_traceable_sessions,
    load_events,
    render_trace,
    run_trace,
    summarize,
)
from aicoder.observability.usage import (
    estimate_usage,
    extract_usage,
    record_model_call,
    ModelCallStats,
)


def _write_events(tmp_path, session_id, events):
    d = tmp_path / ".aicoder" / "events"
    d.mkdir(parents=True, exist_ok=True)
    path = d / (session_id + ".jsonl")
    path.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
        encoding="utf-8",
    )
    return str(path)


SAMPLE_EVENTS = [
    {"event_id": "e1", "session_id": "s1", "iteration": 0, "kind": "step_started",
     "payload": {"mode": "act", "runner_type": "function-calling"}, "created_at": 1},
    {"event_id": "e2", "session_id": "s1", "iteration": 0, "kind": "model_call",
     "payload": {"model": "m1", "input_tokens": 1854, "output_tokens": 218,
                 "duration_ms": 1230, "estimated": False}, "created_at": 2},
    {"event_id": "e3", "session_id": "s1", "iteration": 0, "kind": "tool_call",
     "payload": {"tool_name": "read_file", "tool_input": {"path": "a.py"}}, "created_at": 3},
    {"event_id": "e4", "session_id": "s1", "iteration": 0, "kind": "tool_result",
     "payload": {"observation": "ok", "tool_meta": {"success": True, "tool_name": "read_file"},
                 "files": ["a.py"]}, "created_at": 4},
    {"event_id": "e5", "session_id": "s1", "iteration": 1, "kind": "model_call",
     "payload": {"model": "m1", "input_tokens": 2201, "output_tokens": 380,
                 "duration_ms": 1480, "estimated": True}, "created_at": 5},
    {"event_id": "e6", "session_id": "s1", "iteration": 1, "kind": "verification_result",
     "payload": {"task_id": "lint", "status": "failed"}, "created_at": 6},
    {"event_id": "e7", "session_id": "s1", "iteration": 1, "kind": "recovery_decision",
     "payload": {"action": "retry", "reason": "lint failed"}, "created_at": 7},
]


class TestSummarize:
    def test_aggregates_from_sample_events(self):
        s = summarize(SAMPLE_EVENTS)
        assert s.iterations == 2
        assert s.model_calls == 2
        assert s.input_tokens == 4055
        assert s.output_tokens == 598
        assert s.model_ms == 2710
        assert s.estimated_model_calls == 1
        assert s.tool_calls == 1
        assert s.verification_failed == 1
        assert s.recovery_decisions == 1
        assert sorted(s.files_touched) == ["a.py"]

    def test_empty_events(self):
        s = summarize([])
        assert s.iterations == 0
        assert s.to_dict()["files_touched"] == []


class TestRenderTrace:
    def test_renders_iteration_model_tool_verify_lines(self):
        text = render_trace(SAMPLE_EVENTS, "s1")
        assert "Session s1" in text
        assert "ITERATION 0" in text
        assert "ITERATION 1" in text
        assert "[act / function-calling]" in text
        assert "model   m1" in text
        assert "in 1.9k" in text  # 1854 formatted compactly
        assert "(estimated)" in text
        assert "tool    read_file" in text
        assert "result  ✓ read_file" in text
        assert "verify  ✗ lint [failed]" in text
        assert "recover retry" in text


class TestTraceIo:
    def test_list_sessions_newest_first(self, tmp_path):
        import time as _time

        _write_events(tmp_path, "old", SAMPLE_EVENTS[:1])
        _time.sleep(0.05)
        _write_events(tmp_path, "new", SAMPLE_EVENTS[:1])
        sessions = list_traceable_sessions(str(tmp_path))
        assert [s["session_id"] for s in sessions] == ["new", "old"]

    def test_load_events_skips_corrupt_lines(self, tmp_path):
        path = tmp_path / "x.jsonl"
        path.write_text(
            json.dumps(SAMPLE_EVENTS[0]) + "\nnot json\n\n", encoding="utf-8"
        )
        assert len(load_events(str(path))) == 1
        assert load_events(str(tmp_path / "missing.jsonl")) == []

    def test_run_trace_latest_session(self, tmp_path, capsys):
        _write_events(tmp_path, "s1", SAMPLE_EVENTS)
        rc = run_trace(None, root=str(tmp_path))
        out = capsys.readouterr().out
        assert rc == 0
        assert "s1" in out
        assert "ITERATION 1" in out

    def test_run_trace_json_output(self, tmp_path, capsys):
        _write_events(tmp_path, "s1", SAMPLE_EVENTS)
        rc = run_trace("s1", root=str(tmp_path), as_json=True)
        data = json.loads(capsys.readouterr().out)
        assert rc == 0
        assert data["session_id"] == "s1"
        assert data["summary"]["model_calls"] == 2

    def test_run_trace_unknown_session(self, tmp_path, capsys):
        _write_events(tmp_path, "s1", SAMPLE_EVENTS)
        rc = run_trace("nope", root=str(tmp_path))
        assert rc == 1
        assert "not found" in capsys.readouterr().out

    def test_run_trace_no_events_dir(self, tmp_path, capsys):
        rc = run_trace(None, root=str(tmp_path))
        assert rc == 1


class TestUsageCapture:
    def test_extract_usage_from_response(self):
        resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20))
        assert extract_usage(resp) == (100, 20)

    def test_extract_usage_missing(self):
        assert extract_usage(SimpleNamespace()) is None
        assert extract_usage(SimpleNamespace(usage=None)) is None
        empty = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0))
        assert extract_usage(empty) is None

    def test_estimate_usage(self):
        i, o = estimate_usage([{"role": "user", "content": "x" * 400}], "y" * 80)
        assert i == 100
        assert o == 20

    def test_record_model_call_appends_event(self):
        from aicoder.events.store import AgentEventStore

        store = AgentEventStore("sess")
        stats = ModelCallStats(model="m", duration_ms=50, input_tokens=10, output_tokens=5)
        record_model_call(store, iteration=3, stats=stats)

        events = store.all_events()
        assert len(events) == 1
        assert events[0].kind == "model_call"
        assert events[0].iteration == 3
        assert events[0].payload["input_tokens"] == 10

    def test_record_model_call_none_store_is_noop(self):
        record_model_call(None, iteration=0, stats=ModelCallStats())
