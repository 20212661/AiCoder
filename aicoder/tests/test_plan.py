"""Tests for structured plan state and the update_plan tool."""
from unittest.mock import MagicMock

from aicoder.plan import normalize_status, parse_plan_steps, render_checklist
from aicoder.tools.result import ToolCall
from aicoder.tools.handlers.update_plan_handler import UpdatePlanHandler


class TestParsePlanSteps:
    def test_json_string_input(self):
        steps = parse_plan_steps(
            '[{"description": "read config", "status": "done"},'
            ' {"description": "fix bug", "status": "running"}]'
        )
        assert [s.id for s in steps] == ["plan-1", "plan-2"]
        assert steps[0].status == "completed"
        assert steps[1].status == "running"

    def test_list_input_with_alias_statuses(self):
        assert normalize_status("done") == "completed"
        assert normalize_status("in_progress") == "running"
        assert normalize_status("error") == "failed"
        assert normalize_status("whatever") == "pending"

    def test_invalid_json_raises_valueerror(self):
        try:
            parse_plan_steps("not json [")
            raise AssertionError("expected ValueError")
        except ValueError as exc:
            assert "JSON" in str(exc)

    def test_non_list_raises(self):
        try:
            parse_plan_steps({"description": "x"})
            raise AssertionError("expected ValueError")
        except ValueError:
            pass

    def test_empty_list_raises(self):
        try:
            parse_plan_steps("[]")
            raise AssertionError("expected ValueError")
        except ValueError:
            pass

    def test_missing_description_raises(self):
        try:
            parse_plan_steps('[{"status": "pending"}]')
            raise AssertionError("expected ValueError")
        except ValueError as exc:
            assert "description" in str(exc)


class TestRenderChecklist:
    def test_marks_and_progress(self):
        steps = parse_plan_steps(
            '[{"description": "a", "status": "completed"},'
            ' {"description": "b", "status": "running"},'
            ' {"description": "c"},'
            ' {"description": "d", "status": "failed"}]'
        )
        text = render_checklist(steps)
        assert "[x] a" in text
        assert "[~] b" in text
        assert "[ ] c" in text
        assert "[!] d" in text
        assert "(1/4 completed)" in text


class TestUpdatePlanHandler:
    def _coder(self):
        coder = MagicMock()
        coder.plan_state = []
        sent = []
        coder.io.plan_update = lambda steps: sent.append(steps)
        coder.io.tool_output = lambda *a, **k: None
        return coder, sent

    def test_updates_state_and_notifies(self):
        coder, sent = self._coder()
        handler = UpdatePlanHandler()
        result = handler.execute(
            ToolCall(name="update_plan", params={
                "steps": '[{"description": "step one", "status": "running"}]',
            }),
            coder,
        )
        assert result.success
        assert len(coder.plan_state) == 1
        assert coder.plan_state[0].status == "running"
        assert len(sent) == 1
        assert sent[0][0]["description"] == "step one"
        assert "[~] step one" in result.output

    def test_replacement_semantics(self):
        coder, _ = self._coder()
        handler = UpdatePlanHandler()
        handler.execute(
            ToolCall(name="update_plan", params={"steps": '[{"description": "a"}, {"description": "b"}]'}),
            coder,
        )
        assert len(coder.plan_state) == 2
        handler.execute(
            ToolCall(name="update_plan", params={"steps": '[{"description": "only"}]'}),
            coder,
        )
        assert len(coder.plan_state) == 1
        assert coder.plan_state[0].description == "only"

    def test_invalid_steps_fail_gracefully(self):
        coder, sent = self._coder()
        handler = UpdatePlanHandler()
        result = handler.execute(
            ToolCall(name="update_plan", params={"steps": "garbage"}), coder
        )
        assert not result.success
        assert coder.plan_state == []
        assert sent == []

    def test_registered_in_mode_tool_sets(self):
        from aicoder.modes.config import ALL_TOOLS, READ_ONLY_TOOLS

        assert "update_plan" in ALL_TOOLS
        assert "update_plan" in READ_ONLY_TOOLS


class TestPackerInjection:
    def test_plan_state_injected_into_system_messages(self, tmp_path, monkeypatch):
        import aicoder.coders.message_builder as mb
        from aicoder.context.packer import pack_context
        from aicoder.plan import parse_plan_steps

        monkeypatch.setattr(mb, "build_chat_files_messages", lambda coder: [])

        coder = MagicMock()
        coder.root = str(tmp_path)
        coder.done_messages = []
        coder.cur_messages = []
        coder.map_tokens = 1024
        coder.plan_state = parse_plan_steps('[{"description": "do the thing", "status": "running"}]')

        packed = pack_context(coder, "hi", "act", "cot")
        joined = "\n".join(str(m.get("content", "")) for m in packed.system_messages)
        assert "Current plan" in joined
        assert "do the thing" in joined


class TestRpcNotification:
    def test_jsonrpc_io_emits_plan_update(self):
        from aicoder.rpc_io import JsonRpcIO

        io = JsonRpcIO()
        sent = []
        io._notify = lambda method, params=None: sent.append((method, params))

        io.plan_update([{"id": "plan-1", "description": "x", "status": "pending"}])
        assert sent[0][0] == "plan/update"
        assert sent[0][1]["steps"][0]["description"] == "x"
