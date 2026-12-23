"""AgentRuntime: adapter between existing Coder and LangGraph workflow.

Delegates to AgentAppRunner for runner selection and execution.

Two entry points (W2 / H05):

    run_turn(spec)        -> RunResult   structured: status, evidence, usage
    run_user_turn(text)   -> str | None  the final text, as before W2
"""
from __future__ import annotations

import os

from .exceptions import LLMError
from .graph.workflow import build_agent_graph
from .harness.completion import TaskSpec
from .harness.result import ABORTED_REASONS, RunResult, result_text


class AgentRuntime:
    def __init__(self, coder, checkpointer=None):
        self.coder = coder
        self.checkpointer = checkpointer
        self.graph = build_agent_graph(checkpointer=checkpointer)

    def run_turn(self, spec: TaskSpec) -> RunResult:
        """Run one attempt at *spec* and return its structured result.

        LLM and runtime errors never raise (as before W2): they are reported
        on the IO and returned as a ``failed`` result.  The orchestrator has
        already persisted the terminal event by then.
        """
        try:
            from .agent_app_runner import AgentAppRunner
            result = AgentAppRunner().run_turn(self.coder, spec, self.graph, self.checkpointer)
        except LLMError as err:  # raised before the run owned its own errors
            return self._failed("llm_error", f"[{getattr(err, 'model', '')}] {err}", api=True)
        except Exception as err:
            return self._failed("runtime_error", str(err))
        self.report(result)
        return result

    def run_user_turn(self, user_input: str) -> str | None:
        """Compatibility entry: the final response text, or None when the
        run ended in an error or cancellation."""
        return result_text(self.run_turn(TaskSpec(goal=user_input)))

    def interrupted_tasks(self) -> list:
        """The attempts of this workspace that ended without a terminal
        event and whose process is gone (W5 / H15)."""
        from .recovery.tasks import find_interrupted

        root = getattr(self.coder, "root", "")
        return find_interrupted(root) if isinstance(root, str) and root else []

    def resume_task(self, target: str = "", *, rerun: tuple[str, ...] = ()) -> RunResult | None:
        """Continue an interrupted task — the explicit command, never a
        plain message (W5 / H15).

        Reads the log, compares it with the disk and reports: completed
        steps, pending actions, the remaining budget, the conflicts.  An
        operation whose outcome cannot be verified is not re-run unless the
        user confirms it here, one by one; an approval that was pending when
        the process ended is asked again by the permission step.  Returns
        the result of the continuing attempt, or None when there is no
        interrupted task to continue.
        """
        from .agent_app_runner import AgentAppRunner
        from .recovery.journal import build_plan, report_lines
        from .recovery.tasks import resolve_task

        io = self.coder.io
        root = getattr(self.coder, "root", "")
        found = resolve_task(root, target, only_open=True) if isinstance(root, str) and root else None
        if found is None:
            io.tool_warning(
                "No interrupted task in this workspace to resume"
                + (f" named “{target}”" if target else "") + ". /tasks lists this workspace's tasks."
            )
            return None
        info, events = found
        plan = build_plan(root, events, info.run_id)
        for line in report_lines(plan):
            io.tool_output(line)

        # Nobody can verify these: the user decides, each one explicitly.
        chosen = [op for op in rerun if any(q["op_id"] == op for q in plan.questions())]
        for question in plan.questions():
            if question["op_id"] in chosen:
                continue
            asked = io.confirm_ask(
                "The shell command started before the process ended and its result is unknown.\n"
                f"  Command: {question['command'][:200]}\n"
                "  It will NOT be re-run unless you say so. Run it again now?", default="n",
            )
            if asked:
                chosen.append(question["op_id"])

        result = AgentAppRunner().run_turn(
            self.coder, TaskSpec(goal=plan.goal), self.graph, self.checkpointer,
            resume=plan, rerun=tuple(chosen),
        )
        self.report(result)
        return result

    def report(self, result: RunResult) -> None:
        """Surface a run that ended before its finalize step.

        A run that reached finalize already printed its outcome and archived
        the conversation; these paths did not, so do both here.
        """
        if result.finish_reason not in ABORTED_REASONS:
            return
        io = self.coder.io
        if result.finish_reason == "llm_error":
            io.tool_error(
                f"LLM API FAILURE: {result.error}\n"
                f"  Check: API key, network, model availability.\n"
                f"  Tip: try /model to switch models."
            )
        elif result.finish_reason == "runtime_error":
            io.tool_error(f"Runtime error: {result.error}")
        elif result.status == "cancelled":
            io.tool_warning("Run cancelled — progress so far is kept, nothing was committed.")
        self._finalize_on_error()

    def _failed(self, finish_reason: str, message: str, *, api: bool = False) -> RunResult:
        if api:
            self.coder.io.tool_error(
                f"LLM API FAILURE: {message}\n"
                f"  Check: API key, network, model availability.\n"
                f"  Tip: try /model to switch models."
            )
        else:
            self.coder.io.tool_error(f"Runtime error: {message}")
        self._finalize_on_error()
        return RunResult(run_id="", status="failed", finish_reason=finish_reason,
                         reason=f"运行出错，未能完成：{message}", error=message)

    def _finalize_on_error(self) -> None:
        """Emergency finalization for error/exception paths."""
        coder = self.coder
        coder.done_messages.extend(coder.cur_messages)
        coder.cur_messages = []
        coder._save_session()


def _create_runtime(coder):
    """Factory: build AgentRuntime with optional checkpointer from env."""
    use_checkpoint = os.environ.get("AICODER_LANGGRAPH_CHECKPOINT") == "1"
    checkpointer = None
    if use_checkpoint:
        from .graph.checkpointer import get_checkpointer
        checkpointer = get_checkpointer()
    return AgentRuntime(coder, checkpointer=checkpointer)
