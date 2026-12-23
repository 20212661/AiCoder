"""W4 baseline probe — measures the behaviour that H10–H12 change.

Run from the repo root with the dev venv:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W4\\baseline_probe.py [output.json]

It reports; it does not assert.  Sections that need an API the tree does not
have yet (a run budget, a fake clock) say so instead of failing, so the same
probe produces the "before" column on the pre-W4 tree and the "after" column
once W4 is in.  Only the model is scripted; tools, filesystem, graph,
verifier, event store and the RPC IO are the real implementations.

Sections: budget (model / tool / time, LangGraph step limit), usage (retries,
missing data, duplicates), stall, context (long tool output, call/result
pairing, trim reasons), RPC (what the TUI can see), TUI (what exists).
Private paths are masked in the output.
"""
from __future__ import annotations

import importlib.metadata
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, os.getcwd())

from aicoder.approval import AutoApprovalSettings, ApprovalController  # noqa: E402
from aicoder.history import ChatSummary  # noqa: E402
from aicoder.harness.result import RunResult, Usage  # noqa: E402
from aicoder.observability.trace import summarize  # noqa: E402
from aicoder.rpc_io import JsonRpcIO  # noqa: E402
from aicoder.tests import run_harness as h  # noqa: E402
from aicoder.tests.conftest import invoke_graph, make_tool_call_xml  # noqa: E402
from aicoder.tools.result import ToolCall  # noqa: E402
from aicoder.tools.spec import ParamSpec, ToolSpec  # noqa: E402

try:  # the W4 API; absent on the pre-W4 tree
    from aicoder.harness import budget as budget_module  # noqa: E402
    RunBudget = getattr(budget_module, "RunBudget", None)
except ImportError:  # pragma: no cover - the "before" column
    budget_module, RunBudget = None, None

HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# masking / reporting helpers
# ---------------------------------------------------------------------------


def private_pairs() -> list[tuple[str, str]]:
    home = str(Path.home())
    pairs = [
        (sys.executable, "<python>"),
        (os.getcwd(), "<repo>"),
        (home, "<home>"),
        (tempfile.gettempdir(), "<tmp>"),
        (os.environ.get("USERNAME") or os.environ.get("USER") or "", "<user>"),
        (os.environ.get("COMPUTERNAME", ""), "<host>"),
    ]
    return sorted(((raw, token) for raw, token in pairs if raw and len(raw) > 3),
                  key=lambda pair: -len(pair[0]))


def mask(text: str) -> str:
    for raw, token in private_pairs():
        for form in (raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")):
            text = text.replace(form, token)
    return text


def clean(obj):
    return json.loads(mask(json.dumps(obj, ensure_ascii=False, default=str)))


def section(out: dict, name: str, fn) -> None:
    try:
        out[name] = clean(fn())
    except Exception as exc:  # the probe reports, it does not fail
        out[name] = {"probe_error": mask(f"{type(exc).__name__}: {exc}")}


def workdir(base: Path, name: str, files: dict[str, str] | None = None) -> Path:
    root = base / name
    root.mkdir()
    for rel, content in (files or {}).items():
        (root / rel).write_text(content, encoding="utf-8")
    return root


def outcome(result: RunResult) -> dict:
    return {
        "status": result.status,
        "finish_reason": result.finish_reason,
        "reason": result.reason,
        "usage": result.usage.to_dict(),
    }


def reads(n: int, prefix: str = "f") -> list[str]:
    return [f"Reading {i}.\n" + h.read(f"{prefix}{i}.txt") for i in range(n)]


def reads_dir(base: Path, name: str, n: int, prefix: str = "f") -> Path:
    return workdir(base, name, {f"{prefix}{i}.txt": "x\n" for i in range(n)})


def no_budget_api(*what: str) -> dict:
    return {"available": False, "note": "no run budget API on this tree: " + ", ".join(what)}


def register_params(coder, name: str, params: list[str]) -> None:
    """Let the XML parser recognise every parameter a tool really has (the
    test registry only knows the first one or two)."""
    coder.tool_registry.register(ToolSpec(
        name=name, description=name,
        parameters=[ParamSpec(name=p, required=(p in ("path", "regex")), description=p, usage=p)
                    for p in params],
    ))


def wire(coder, root: Path, session: str) -> None:
    coder.session_id = session
    coder._approval = ApprovalController(AutoApprovalSettings())
    coder.touched = h.TouchedFiles()
    coder.working_set = None
    coder._symbol_index = None
    coder.repo = None


def quiet_prompt():
    """The system prompt is not what is measured; keep it tiny and stable."""
    from contextlib import ExitStack

    stack = ExitStack()
    for name, value in (("build_system_messages", [{"role": "system", "content": "sys"}]),
                        ("build_chat_files_messages", []), ("build_mode_messages", [])):
        patcher = patch(f"aicoder.coders.message_builder.{name}")
        stack.enter_context(patcher).return_value = value
    return stack


# ---------------------------------------------------------------------------
# budget
# ---------------------------------------------------------------------------


def budget_sections(tmp: Path) -> dict:
    out: dict = {}

    def default_cap():
        root = reads_dir(tmp, "cap-default", 8)
        result = h.run(h.make_coder(root, reads(8)), "read every file")
        return {**outcome(result), "tool_calls_executed": result.usage.tool_calls,
                "terminal_events": len(h.finished(root))}

    def nudge_past_the_cap():
        # 4 tool rounds, "Done." with nothing changed (the judge grants one
        # reminder), then another tool round: does the reminder buy a call
        # beyond the cap?
        root = reads_dir(tmp, "cap-nudge", 5)
        coder = h.make_coder(root, reads(4) + ["Done.", h.read("f4.txt")])
        result = h.run(coder, "read every file")
        return {**outcome(result), "max_loops_in_state": 5}

    def several_calls_per_response():
        # three tool calls in ONE model response: executed vs counted
        root = reads_dir(tmp, "cap-tools", 3)
        coder = h.make_coder(root, ["All.\n" + "".join(h.read(f"f{i}.txt") for i in range(3)), "Done."])
        requests = h.recording_cot(coder)
        result = h.run(coder, "read them")
        executed = sum(1 for m in requests[-1]
                       if m.get("role") == "user" and str(m.get("content", "")).startswith("[read_file]"))
        return {**outcome(result), "tool_calls_executed": executed,
                "tool_calls_counted": result.usage.tool_calls,
                "tool_limit": None}

    def cap_set_to_2():
        if RunBudget is None:
            return no_budget_api("max_loops is a constant in agent_app_runner.py")
        root = reads_dir(tmp, "cap-2", 4)
        coder = h.make_coder(root, reads(4))
        result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=2))
        return {**outcome(result), "model_calls_requested_by_script": 4,
                "terminal_events": len(h.finished(root))}

    def tool_cap_1():
        if RunBudget is None:
            return no_budget_api("no tool-call limit")
        root = reads_dir(tmp, "cap-tool-1", 4)
        coder = h.make_coder(root, reads(4))
        result = h.run(coder, "read every file", budget=RunBudget(max_tool_calls=1))
        return {**outcome(result), "tool_calls_executed": result.usage.tool_calls}

    def time_budget():
        if RunBudget is None or not hasattr(budget_module, "FakeClock"):
            return no_budget_api("no time limit, no injectable clock")
        root = reads_dir(tmp, "cap-time", 4)
        clock = budget_module.FakeClock(start=1000.0)
        coder = h.make_coder(root, reads(4))
        inner = coder.main_model.send_completion

        def slow_send(messages, stream=False):
            clock.advance(6.0)  # every model call takes six seconds
            return inner(messages, stream=stream)

        coder.main_model.send_completion = slow_send
        with patch.object(budget_module, "monotonic", clock.monotonic):
            result = h.run(coder, "read every file", budget=RunBudget(max_seconds=10))
        return {**outcome(result), "model_calls_requested_by_script": 4,
                "terminal_events": len(h.finished(root)), "clock_at_end": clock.now}

    def langgraph_step_limit():
        # A larger loop budget driven straight through the graph, the way
        # aicoder/tests/conftest.invoke_graph does it: does LangGraph's own
        # step limit cut the run before the loop budget does?
        loops = 40
        root = reads_dir(tmp, "cap-langgraph", loops)
        coder = h.make_graph_coder(reads(loops), root=str(root))
        coder.session_id = "probe-langgraph"
        info: dict = {"max_loops": loops, "graph_steps_if_all_loops_run": 1 + 7 * loops}
        try:
            final = invoke_graph(coder, "read every file", max_loops=loops)
            info["returned"] = {"phase": final.get("phase"), "loop_count": final.get("loop_count"),
                                "status": (final.get("run_result") or {}).get("status")}
        except Exception as exc:
            info["raised"] = type(exc).__name__
        finally:
            from aicoder.graph.state import unregister_coder
            unregister_coder("probe-langgraph")
        info["model_calls_made"] = coder.main_model._call_idx
        runner_source = Path("aicoder", "agent_app_runner.py").read_text(encoding="utf-8")
        info["recursion_limit_passed_explicitly"] = "recursion_limit" in runner_source
        return info

    section(out, "default model-call cap", default_cap)
    section(out, "reminder grants a call past the cap", nudge_past_the_cap)
    section(out, "three tool calls in one response", several_calls_per_response)
    section(out, "model cap set to 2, a third call is requested", cap_set_to_2)
    section(out, "tool cap set to 1", tool_cap_1)
    section(out, "time budget 10 s, 6 s per model call (fake clock)", time_budget)
    section(out, "loop budget of 40 through the graph", langgraph_step_limit)
    return out


# ---------------------------------------------------------------------------
# usage
# ---------------------------------------------------------------------------


def usage_sections(tmp: Path) -> dict:
    out: dict = {}

    def llm_error():
        root = workdir(tmp, "usage-llm-error")
        coder = h.make_coder(root, ["unused"])
        seen = {"attempts": 0}

        def boom(*_a, **_k):
            seen["attempts"] += 1
            raise RuntimeError("API down")

        coder.main_model.send_completion = boom
        coder.main_model.simple_send = boom
        with patch("time.sleep"):
            result = h.run(coder, "anything")
        calls = [e["payload"] for e in h.events(root) if e["kind"] == "model_call"]
        return {**outcome(result), "requests_sent_to_provider": seen["attempts"],
                "model_call_events": calls, "terminal_events": len(h.finished(root))}

    def retry_then_ok():
        root = workdir(tmp, "usage-retry", {"calc.py": h.GOOD})
        coder = h.make_coder(root, ["Hello."])
        inner = coder.main_model.send_completion
        seen = {"attempts": 0}

        def flaky(messages, stream=False):
            seen["attempts"] += 1
            if seen["attempts"] == 1:
                raise RuntimeError("transient")
            return inner(messages, stream=stream)

        coder.main_model.send_completion = flaky
        with patch("time.sleep"):
            result = h.run(coder, "say hello", expect_change=False)
        calls = [e["payload"] for e in h.events(root) if e["kind"] == "model_call"]
        return {**outcome(result), "requests_sent_to_provider": seen["attempts"],
                "model_call_events": calls}

    def no_usage_fields():
        result = RunResult.from_dict({"run_id": "r1", "status": "succeeded", "final_response": "ok"})
        d = result.usage.to_dict()
        return {"usage": d, "looks_like_a_real_zero": d.get("input_tokens") == 0 and not d.get("estimated")}

    def event_without_tokens():
        ev = {"event_id": "e1", "kind": "model_call", "payload": {"model": "m", "duration_ms": 5}}
        return {"usage": Usage.from_events([ev]).to_dict(),
                "trace_summary": summarize([ev, {"kind": "tool_call", "payload": {}}]).to_dict()}

    def duplicated_events():
        ev = {"event_id": "e1", "kind": "model_call",
              "payload": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01}}
        tool = {"event_id": "e2", "kind": "tool_call", "payload": {}}
        return {"once": Usage.from_events([ev, tool]).to_dict(),
                "replayed": Usage.from_events([ev, tool, ev, tool]).to_dict()}

    def cli_lines():
        root = workdir(tmp, "usage-cli", {"calc.py": h.GOOD})
        coder = h.make_coder(root, ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."],
                             confirm=[True])
        h.run(coder, "fix calc.py")
        lines = coder.io.outputs
        return {"run_lines": [x for x in lines if x.startswith("[run]")],
                "lines_mentioning_usage": [x for x in lines if "token" in x.lower() or "usage" in x.lower()]}

    section(out, "every request fails (3 attempts)", llm_error)
    section(out, "first attempt fails, second succeeds", retry_then_ok)
    section(out, "result without a usage record", no_usage_fields)
    section(out, "model_call event without token fields", event_without_tokens)
    section(out, "the same events replayed twice", duplicated_events)
    section(out, "what the CLI prints after a run", cli_lines)
    return out


# ---------------------------------------------------------------------------
# stall
# ---------------------------------------------------------------------------


def search_rounds(n: int) -> list[str]:
    call = make_tool_call_xml("search_files", regex="needle", path=".")
    return [f"Looking {i}.\n{call}" for i in range(n)]


def stall_sections(tmp: Path) -> dict:
    out: dict = {}

    def same_action_same_result():
        root = workdir(tmp, "stall-search", {"a.txt": "needle here\n", "b.txt": "nothing\n"})
        coder = h.make_coder(root, search_rounds(6))
        register_params(coder, "search_files", ["path", "regex", "file_pattern"])
        requests = h.recording_cot(coder)
        result = h.run(coder, "find every needle")
        markers = ("repeat", "same action", "stall", "相同", "重复")
        notices = [
            i for i, msgs in enumerate(requests)
            if any(w in str(m.get("content", "")).lower() for m in msgs[-2:] for w in markers)
        ]
        results = {m.get("content", "") for msgs in requests for m in msgs
                   if m.get("role") == "user" and str(m.get("content", "")).startswith("[search_files]")}
        return {**outcome(result), "identical_rounds_in_script": 6,
                "requests_with_a_repeat_notice": notices,
                "distinct_search_results_shown": len(results), "requests": len(requests),
                "first_result": sorted(results)[0][:80] if results else None}

    def write_same_content():
        # the content written is already on disk: no version ever changes
        root = workdir(tmp, "stall-write", {"calc.py": h.GOOD})
        same = h.write("calc.py", h.GOOD)
        coder = h.make_coder(root, [f"Writing {i}.\n{same}" for i in range(4)], confirm=[True] * 4)
        requests = h.recording_cot(coder)
        result = h.run(coder, "change calc.py")
        markers = ("repeat", "same action", "stall", "相同", "重复")
        notices = [
            i for i, msgs in enumerate(requests)
            if any(w in str(m.get("content", "")).lower() for m in msgs[-2:] for w in markers)
        ]
        return {**outcome(result), "model_calls": result.usage.model_calls,
                "file_version_changed": result.changed_files != {},
                "requests_with_a_repeat_notice": notices}

    section(out, "the same search six times, same result", same_action_same_result)
    section(out, "the same no-op write four times", write_same_content)
    return out


# ---------------------------------------------------------------------------
# context
# ---------------------------------------------------------------------------


def text_of(m: dict) -> str:
    return m.get("content") or ""


def is_call(m: dict) -> bool:
    return m.get("role") == "assistant" and bool(m.get("tool_calls"))


def is_result(m: dict) -> bool:
    """A tool result as either runner writes it: an FC ``tool`` message, or a
    CoT ``[tool] Result:`` / ``[tool] FAILED:`` user message."""
    if m.get("role") == "tool":
        return True
    if m.get("role") == "user" and text_of(m).startswith("["):
        head = text_of(m).split("\n", 1)[0]
        return "Result:" in head or "FAILED:" in head
    return False


def pairing(messages: list[dict]) -> dict:
    """Stray results and unanswered calls.  A result is paired when the
    message right before it is the call it answers; a call is answered when
    at least one result follows it directly."""
    stray = unanswered = 0
    for i, m in enumerate(messages):
        if is_call(m):
            if not (i + 1 < len(messages) and is_result(messages[i + 1])):
                unanswered += 1
        elif is_result(m) and not (i > 0 and is_call(messages[i - 1])):
            stray += 1
    return {"tool_result_without_call": stray, "tool_call_without_result": unanswered}


def request_report(messages: list[dict], goal: str, token_fn) -> dict:
    results = [m for m in messages if is_result(m)]
    return {
        "tokens": token_fn(messages),
        "goal_present": any(m.get("role") == "user" and text_of(m) == goal for m in messages),
        "tool_results": len(results),
        "tool_output_tokens": sum(token_fn([m]) for m in results),
        **pairing(messages),
    }


class SummaryModel:
    """Answers a summarization request without a script step; counts the calls."""

    name = "summary-model"
    info = {"max_input_tokens": 12000}

    def __init__(self, inner):
        self.inner, self.calls = inner, 0

    def token_count(self, messages):
        return self.inner.token_count(messages)

    def simple_send(self, messages):
        self.calls += 1
        return "(summary of the earlier messages)"


def big_files(root: Path, n: int, lines: int = 300) -> None:
    for i in range(n):
        (root / f"big{i}.txt").write_text(
            "".join(f"line {j:04d} " + "x" * 90 + "\n" for j in range(lines)), encoding="utf-8")


GOAL = "summarise the big files"
WINDOW = 12000
RESERVE = 4096


def read_big(i: int) -> str:
    return make_tool_call_xml("read_file", path=f"big{i}.txt", start_line=1, end_line=300)


def long_outputs(tmp: Path, runner: str) -> dict:
    from aicoder.agent_runtime import AgentRuntime
    from aicoder.harness.completion import TaskSpec
    from aicoder.tests.conftest import make_graph_coder

    root = workdir(tmp, f"ctx-{runner}")
    big_files(root, 4)
    if runner == "cot":
        script = [f"Reading {i}.\n" + read_big(i) for i in range(4)] + ["Done."]
        coder = make_graph_coder(responses=script, mode="act", root=str(root))
        register_params(coder, "read_file", ["path", "start_line", "end_line"])
        wire(coder, root, f"probe-ctx-{runner}")
        capture = h.recording_cot(coder)
        requests = capture
        monkeypatch = None
    else:
        responses = [(f"Reading {i}.", [("read_file", {"path": f"big{i}.txt", "start_line": "1", "end_line": "300"})])
                     for i in range(4)] + [("Done.", [])]
        coder = make_graph_coder(responses=[], mode="act", root=str(root))
        wire(coder, root, f"probe-ctx-{runner}")
        monkeypatch = pytest.MonkeyPatch()
        scripted = h.use_function_calling(coder, monkeypatch, responses)
        requests = scripted.requests
    coder.main_model.max_input_tokens = WINDOW
    summary_model = SummaryModel(coder.main_model)
    coder.summarizer = ChatSummary(models=[summary_model], max_tokens=RESERVE)
    try:
        with quiet_prompt():
            result = AgentRuntime(coder).run_turn(TaskSpec(goal=GOAL))
    finally:
        if monkeypatch is not None:
            monkeypatch.undo()
    return {
        "window_tokens": WINDOW, "reserve_tokens": RESERVE, "limit_tokens": WINDOW - RESERVE,
        "tool_trace_budget_tokens": 8000,
        "requests": [request_report(msgs, GOAL, coder.main_model.token_count) for msgs in requests],
        "summary_model_calls_not_in_usage": summary_model.calls,
        "reported_model_calls": result.usage.model_calls,
        "status": result.status,
    }


def read_file_default_range(tmp: Path) -> dict:
    root = workdir(tmp, "ctx-read-range")
    big_files(root, 1)
    coder = h.make_coder(root, ["Done."])
    result = coder.tool_executor.execute(ToolCall(name="read_file", params={"path": "big0.txt"}, id="p"),
                                         skip_permission=True)
    return {"file_lines": 300, "lines_returned": sum(1 for line in result.output.splitlines() if "|" in line),
            "documented_default": 500}


def fc_history(long: bool = False) -> list[dict]:
    body = "y" * 400 if long else "y"
    user = "read a.py and b.py" + body[:100]

    def call(call_id: str) -> dict:
        return {"id": call_id, "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}

    return [
        {"role": "user", "content": user},
        {"role": "assistant", "content": None, "tool_calls": [call("x"), call("y")]},
        {"role": "tool", "tool_call_id": "x", "content": body},
        {"role": "tool", "tool_call_id": "y", "content": body},
        {"role": "user", "content": user},
        {"role": "assistant", "content": None, "tool_calls": [call("z")]},
        {"role": "tool", "tool_call_id": "z", "content": body},
    ]


def history_trim_pairing():
    from aicoder.context.packer import _trim_to_budget

    kept = _trim_to_budget(fc_history(long=True), 350)
    return {"budget_tokens": 350, "kept_roles": [m["role"] for m in kept], **pairing(kept)}


def condense_split_pairing():
    from aicoder.context.condense import CondensedBlock, apply_condensation_to_history_view

    kept = apply_condensation_to_history_view(
        fc_history(), CondensedBlock(summary="older work", covered_event_ids=["e1"]),
    )
    return {"kept_roles": [m["role"] for m in kept], **pairing(kept)}


def trim_reasons(tmp: Path):
    from aicoder.context.packer import pack_context

    coder = h.make_coder(workdir(tmp, "ctx-pack"), ["Done."])
    coder.done_messages = [
        msg for i in range(12)
        for msg in (
            {"role": "user", "content": f"question {i} " + "q" * 400},
            {"role": "assistant", "content": f"[read_file] Result:\n{'r' * 4000}"},
        )
    ]
    with quiet_prompt():
        packed = pack_context(coder, user_input="", mode="act", runner_type="cot")
    return {"layer_trace_keys": sorted(packed._layer_trace),
            "messages_flagged_trimmed": sum(1 for m in packed.conversation_messages
                                            if m.get("_trace_trimmed") or m.get("_focused_trimmed")),
            "tool_trace_budget_tokens": 8000,
            "tool_output_tokens_sent": sum(len(text_of(m)) // 4 for m in packed.conversation_messages
                                           if "Result:" in text_of(m))}


def context_sections(tmp: Path) -> dict:
    out: dict = {}
    section(out, "read_file without end_line on a 300-line file", lambda: read_file_default_range(tmp))
    section(out, "four 30 KB reads in one run (CoT runner)", lambda: long_outputs(tmp, "cot"))
    section(out, "four 30 KB reads in one run (Function Calling)", lambda: long_outputs(tmp, "fc"))
    section(out, "history trimmed to 350 tokens (FC history)", history_trim_pairing)
    section(out, "condensation keeps the last messages (FC history)", condense_split_pairing)
    section(out, "what pack_context records about trimming", lambda: trim_reasons(tmp))
    return out


# ---------------------------------------------------------------------------
# RPC
# ---------------------------------------------------------------------------


def rpc_run(root: Path, responses: list[str], goal: str) -> tuple[RunResult, list[dict]]:
    rpc = JsonRpcIO()
    rpc.writer = io.StringIO()
    coder = h.make_coder(root, responses, approval=ApprovalController(AutoApprovalSettings(edit_files=True)))
    coder.io = rpc
    result = h.run(coder, goal)
    messages = [json.loads(line) for line in rpc.writer.getvalue().splitlines() if line.strip()]
    return result, messages


def rpc_view(result: RunResult, messages: list[dict]) -> dict:
    methods = [m.get("method") for m in messages]
    statuses = [m["params"].get("phase") for m in messages if m.get("method") == "status/update"]
    carries_status = [
        m.get("method") for m in messages
        if isinstance(m.get("params"), dict)
        and (m["params"].get("status") in ("succeeded", "failed", "budget_exhausted", "unverified", "blocked")
             or isinstance(m["params"].get("result"), dict) and m["params"]["result"].get("status"))
    ]
    return {
        "run_status": result.status,
        "methods_in_order": sorted(set(methods), key=methods.index),
        "notification_count": len(methods),
        "run_level_notifications": [m for m in methods if m.startswith("run/") or m.startswith("verification/")],
        "last_status_update_phase": statuses[-1] if statuses else None,
        "notifications_carrying_the_run_status": sorted(set(carries_status), key=carries_status.index),
        "any_run_id": any(isinstance(m.get("params"), dict) and "run_id" in m["params"] for m in messages),
        "any_sequence_number": any(isinstance(m.get("params"), dict) and "seq" in m["params"] for m in messages),
    }


def rpc_sections(tmp: Path) -> dict:
    out: dict = {}

    def success():
        root = workdir(tmp, "rpc-success", {"calc.py": h.GOOD})
        result, messages = rpc_run(
            root, ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."], "fix calc.py")
        return rpc_view(result, messages)

    def failure():
        root = workdir(tmp, "rpc-failure", {"calc.py": h.GOOD})
        broken = "def add(a, b):\n    return a + (\n"
        result, messages = rpc_run(root, ["Breaking.\n" + h.write("calc.py", broken), "Done."], "break calc.py")
        return rpc_view(result, messages)

    def budget():
        root = reads_dir(tmp, "rpc-budget", 6)
        result, messages = rpc_run(root, reads(6), "read every file")
        return rpc_view(result, messages)

    def event_fields():
        root = workdir(tmp, "rpc-events", {"calc.py": h.GOOD})
        rpc_run(root, ["Done."], "say hi")
        events = h.events(root)
        return {"event_count": len(events), "fields_of_first_event": sorted(events[0]) if events else [],
                "kinds": sorted({e["kind"] for e in events})}

    section(out, "a succeeded run over RPC", success)
    section(out, "a failed run over RPC", failure)
    section(out, "a budget-exhausted run over RPC", budget)
    section(out, "persisted event fields", event_fields)
    return out


# ---------------------------------------------------------------------------
# TUI (static facts)
# ---------------------------------------------------------------------------


def tui_sections() -> dict:
    tui = Path(os.getcwd()) / "aicoder-tui"
    stores = sorted(p.name for p in (tui / "src" / "stores").glob("*.ts"))
    protocol = (tui / "src" / "rpc" / "protocol.ts").read_text(encoding="utf-8")
    hook = (tui / "src" / "hooks" / "useBackend.ts").read_text(encoding="utf-8")
    status_bar = (tui / "src" / "official-ink" / "components" / "StatusBar.tsx").read_text(encoding="utf-8")
    names = ("run/started", "run/progress", "verification/result", "run/finished")
    return {
        "stores": stores,
        "run_store": "runStore.ts" in stores,
        "protocol_knows": [name for name in names if f'"{name}"' in protocol],
        "hook_wires": [name for name in names if f'"{name}"' in hook],
        "status_bar_shows_usage": "usage" in status_bar.lower() or "token" in status_bar.lower(),
        "status_bar_idle_label": "ready" if '"● ready"' in status_bar else None,
        "tests": sorted(p.name for p in (tui / "tests").glob("*.test.ts")),
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def environment() -> dict:
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, encoding="utf-8")
    versions = {}
    for dist in ("langgraph", "pytest", "litellm"):
        try:
            versions[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            versions[dist] = "not installed"
    node = shutil.which("node")
    return {"platform": platform.platform(), "python": sys.version.split()[0],
            "node": subprocess.run(["node", "--version"], capture_output=True, encoding="utf-8").stdout.strip()
            if node else "not found",
            "packages": versions, "head": head.stdout.strip(),
            "run_budget_api": RunBudget is not None}


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "baseline_probe_output.json"
    tmp = Path(tempfile.mkdtemp(prefix="w4-baseline-"))
    out: dict = {"environment": environment()}
    out["budget"] = budget_sections(tmp)
    out["usage"] = usage_sections(tmp)
    out["stall"] = stall_sections(tmp)
    out["context"] = context_sections(tmp)
    out["rpc"] = rpc_sections(tmp)
    out["tui"] = tui_sections()
    text = mask(json.dumps(clean(out), ensure_ascii=False, indent=2))
    leaks = [raw for raw, _ in private_pairs() if raw in text]
    assert not leaks, f"probe output would leak private paths: {leaks!r}"
    target.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {target.name}")
    for group, sections in out.items():
        if isinstance(sections, dict):
            for name, value in sections.items():
                if isinstance(value, dict) and "probe_error" in value:
                    print(f"  !! {group} / {name}: {value['probe_error']}")


if __name__ == "__main__":
    main()
