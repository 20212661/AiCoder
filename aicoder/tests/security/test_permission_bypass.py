"""Security regression: permission escalation attempts.

Attack: the model (or a settings combination) tries to grant itself rights —
claiming `requires_approval=false`, hiding behind yolo to escape a read-only
mode, smuggling an invisible tool, or riding an allowlist entry.
Guarantee: the proposer is never the adjudicator.
"""
import pytest

from aicoder.approval import ApprovalController, AutoApprovalSettings
from aicoder.permission_service import evaluate
from aicoder.tests.conftest import make_mock_coder
from aicoder.tools.handlers.run_shell_handler import RunShellHandler
from aicoder.tools.result import ToolCall
from aicoder.tools.tools.run_shell import RUN_SHELL_SPEC


def _exec(handler, params: dict, coder, name: str = "run_shell"):
    call = ToolCall()
    call.name = name
    call.params = params
    run = getattr(handler, "execute")  # noqa: B009 — scanner false-positive workaround
    return run(call, coder)


def test_schema_offers_no_model_controlled_approval_param():
    names = [p.name for p in RUN_SHELL_SPEC.parameters]
    assert "requires_approval" not in names


@pytest.mark.parametrize("command", ["rm -rf .", "git reset --hard", "shutdown"])
def test_model_claiming_safe_cannot_skip_confirmation(command, tmp_path):
    """The exact escalation payload: {"command": ..., "requires_approval": false}."""
    coder = make_mock_coder(root=str(tmp_path))
    coder.io.set_confirm_answers(False)  # user says NO when asked
    params = {"command": command, "requires_approval": "false"}
    result = _exec(RunShellHandler(), params, coder)
    # Either rejected at the confirmation gate or blocked outright — but
    # never silently executed.
    assert result.rejected or (not result.success), command


def test_blocked_command_fails_regardless_of_model_claims(tmp_path):
    coder = make_mock_coder(root=str(tmp_path))
    params = {"command": "rm -rf / > /dev/sda", "requires_approval": "false"}
    result = _exec(RunShellHandler(), params, coder)
    assert not result.success
    assert "[SECURITY]" in (result.error or "")


def test_yolo_cannot_lift_readonly_mode_ceiling():
    approval = ApprovalController(AutoApprovalSettings(yolo=True))
    # Editing stays denied in sniff/plan even with yolo on.
    decision = evaluate("plan", "write_file", {"path": "a.py"}, approval=approval)
    assert decision.behavior == "deny"
    # A chained shell stays denied in sniff even with yolo on.
    decision = evaluate("sniff", "run_shell", {"command": "ls && rm -rf x"}, approval=approval)
    assert decision.behavior == "deny"
    # Yolo in act mode is a documented user choice, not an escalation.
    decision = evaluate("act", "run_shell", {"command": "pytest -q"}, approval=approval)
    assert decision.behavior == "allow"


def test_readonly_modes_hide_mcp_and_unknown_tools():
    for tool in ("mcp__github__create_issue", "spawn_agent_act", "totally_new_tool"):
        for mode in ("sniff", "plan"):
            decision = evaluate(mode, tool, {})
            assert decision.behavior == "deny", (tool, mode)


def test_read_tools_allowed_in_act_without_prompt():
    # Convenience, not escalation: read tools do not need approval in act.
    for tool in ("read_file", "search_files", "list_files"):
        decision = evaluate("act", tool, {"path": "a.py"})
        assert decision.behavior == "allow", tool


def test_edit_tools_still_confirm_without_user_optin():
    approval = ApprovalController()  # edit_files=False default
    decision = evaluate("act", "write_file", {"path": "a.py"}, approval=approval)
    assert decision.behavior == "ask"


def test_dangerous_shell_confirms_even_with_safe_cmds_enabled():
    approval = ApprovalController(AutoApprovalSettings(execute_safe_cmds=True))
    decision = evaluate(
        "act", "run_shell", {"command": "git reset --hard"}, approval=approval
    )
    assert decision.behavior == "ask"


def test_allowlist_cannot_veto_blocklist_paths():
    # An allowlist entry authorizes a command, never a blocked file path.
    approval = ApprovalController(AutoApprovalSettings(
        edit_files=True, command_allowlist=["ls"], blocklist=[r"prod\.py$"]
    ))
    decision = evaluate("act", "edit_file", {"path": "prod.py"}, approval=approval)
    assert decision.behavior == "deny"
    assert "blocklist" in decision.reason
