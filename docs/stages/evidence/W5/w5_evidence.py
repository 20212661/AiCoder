"""W5 evidence generator — the acceptance cases W5-1 … W5-5 (docs/stages/W5.md).

Regenerates everything under ``cases/``, ``timelines/`` and
``environment.json`` from real runs: the real runtime, tools, filesystem,
graph, verifier, event store and git, with only the model scripted, and a
REAL process ending at each fault point — the same harness the tests use
(``aicoder/tests/w5_harness.py``).  Run from the repo root with the dev venv:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W5\\w5_evidence.py

For every case it saves, as JSON and as a readable timeline:

    what the log looked like when the process ended (every event with its
    seq and the digests it carries), what was on disk and in git then, the
    report the next process printed, what the log / disk / git looked like
    after it continued, and each pass condition of the stage table checked
    against the bytes, the log and git — never against "a method ran".

Private paths are masked in every artifact (<repo>, <home>, <tmp>, <python>,
<user>, <sys-python>).
"""
from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W5 -> repo root
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from aicoder.approval import AutoApprovalSettings, ApprovalController  # noqa: E402
from aicoder.harness.result import RunResult  # noqa: E402
from aicoder.recovery import journal as j  # noqa: E402
from aicoder.recovery import tasks as T  # noqa: E402
from aicoder.recovery.checkpoint_guard import CheckpointGuard  # noqa: E402
from aicoder.tests import run_harness as h  # noqa: E402
from aicoder.tests import w5_harness as w  # noqa: E402
from aicoder.workspace import baseline as wb  # noqa: E402

CLEAN = w.clean
MASK = w.mask
OTHERS = w.OTHERS
ASK = w.SAME_SETTINGS["ask"]


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------


def save(relative: str, content) -> None:
    path = HERE / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
    text = MASK(content)
    leaks = [raw for raw, _token in w.private_pairs() if raw in text]
    assert not leaks, f"evidence would leak private paths: {leaks!r}"
    path.write_text(text, encoding="utf-8", newline="\n")


def result_view(result) -> dict:
    if result is None:
        return None
    budget = result.budget or {}
    return CLEAN({
        "run_id": result.run_id, "status": result.status, "finish_reason": result.finish_reason,
        "reason": result.reason, "changed_files": result.changed_files,
        "unresolved_changes": result.unresolved_changes, "resumed_from": result.resumed_from,
        "budget_used": budget.get("used"), "tool_calls": result.usage.tool_calls,
    })


def events_view(events: list[dict]) -> list[dict]:
    return CLEAN([w.brief(e) | {"seq": e.get("seq"), "kind": e["kind"]} for e in events])


def disk(crash: w.Crash, names=()) -> dict:
    return CLEAN(crash.look(tuple(names)))


# ---------------------------------------------------------------------------
# a readable timeline
# ---------------------------------------------------------------------------

MARK = {
    "before_write": "after op_started, before the first byte was written",
    "after_write": "after the bytes landed, before the result event",
    "before_checkpoint": "after the result event, before the checkpoint",
    "after_shell": "after the command ran, before its result was recorded",
    "waiting_approval": "while waiting for the user's approval",
}


def describe(event: dict) -> str:
    kind, p = event["kind"], event.get("payload") or {}
    meta = p.get("tool_meta") or {}
    op = p.get("tool_call_id") or p.get("op_id") or ""
    tool = p.get("tool_name") or p.get("tool") or meta.get("tool_name") or ""
    what = ""
    if kind == "tool_call":
        what = f"{tool} {op} — intent: {json.dumps(p.get('tool_input'), ensure_ascii=False)[:90]}"
    elif kind == "op_started":
        targets = ", ".join(f"{t['path']}: before {w.short(t.get('before'))}, will be {w.short(t.get('content'))}"
                            for t in p.get("targets") or []) or "no file target (outcome not verifiable)"
        what = f"{tool} {op} — start recorded: {targets}"
    elif kind in ("tool_result", "tool_error"):
        effects = "; ".join(f"{e.get('action')} {e.get('path') or ''} {w.short(e.get('before'))}→{w.short(e.get('after'))}"
                            .strip() for e in meta.get("effects") or []) or "no file effect"
        what = f"{tool} {op} — result: {'ok' if meta.get('success') else 'failed'}{', recovered' if p.get('recovered') else ''}; {effects}"
    elif kind == "tool_skipped":
        what = f"{tool} {op} — not executed: {p.get('code')}"
    elif kind == "checkpoint_skip":
        what = f"{tool} {op} — skipped: already done"
    elif kind == "run_checkpoint":
        what = f"covers seq {p.get('last_event_seq')}; versions " + ", ".join(
            f"{k}={w.short(v)}" for k, v in (p.get("versions") or {}).items())
    elif kind == "run_started":
        what = f"run {p.get('run_id')}" + (f", continues {p.get('resumed_from')}" if p.get("resumed_from") else "")
    elif kind == "run_finished":
        what = f"{p.get('status')} / {p.get('finish_reason')}; changed " + ", ".join(p.get("changed_files") or [])
    elif kind == "budget_updated":
        what = f"{p.get('dimension')} → used {json.dumps(p.get('used'), ensure_ascii=False)}"
    elif kind in ("verification_result", "baseline_result"):
        what = f"{p.get('task_id')} {p.get('status')}"
    return f"| {event.get('seq')} | `{kind}` | {what} |"


def timeline_md(name: str, title: str, crash: w.Crash, ended: list[dict], report: list[str], after: list[dict],
                result_view_: dict, extra_note: str = "") -> str:
    """*ended*: the events as the crash left them — read BEFORE anything
    continues the task, or the "when the process ended" table would show
    what came after."""
    before = ended
    lines = [f"# {name} — {title}", "",
             f"- 脚本：`{w.SCENARIOS[crash.scenario.partition('-fc')[0]]['goal']}`；工作区是独立的 Git 临时仓库；只替换模型",
             f"- 终止点：`{crash.point}`（{MARK[crash.point]}），子进程退出码 {crash.exit_code}",
             f"- 用户原有的未提交改动：{'已暂存 / 未暂存 / 未跟踪各一个' if (crash.root / 'staged.txt').exists() else '无'}",
             extra_note, "",
             "## 中断时的事件日志", "",
             "| seq | 事件 | 内容 |", "|---:|---|---|"]
    lines += [describe(e) for e in before]
    lines += ["", "## 中断时磁盘上的文件", "", "```json",
              json.dumps({k: disk(crash)[k] for k in ("files", "index", "git_status")}, ensure_ascii=False, indent=1),
              "```"]
    if report:
        lines += ["", "## 重启后 `/resume-task` 打印的报告", "", "```"] + [line for line in report] + ["```"]
    if after:
        lines += ["", "## 恢复后新增的事件", "", "| seq | 事件 | 内容 |", "|---:|---|---|"]
        lines += [describe(e) for e in after]
    if result_view_:
        lines += ["", "## 恢复后这一次尝试的结果", "", "```json",
                  json.dumps(result_view_, ensure_ascii=False, indent=1), "```"]
    lines += ["", "## 恢复后的磁盘", "", "```json",
              json.dumps({k: disk(crash)[k] for k in ("files", "index", "git_status")}, ensure_ascii=False, indent=1),
              "```", ""]
    return "\n".join(lines)


def resume_views(crash: w.Crash, **kw):
    result, io = w.resume(crash.root, crash.session, **kw)
    return result, w.lines_of(io), io, w.after_resume(crash)


# ---------------------------------------------------------------------------
# W5-1  ended before the write
# ---------------------------------------------------------------------------


def w5_1(tmp: Path) -> None:
    out: dict = {}
    c = w.crash(tmp, "e-w5-1", "append", "before_write")
    before = disk(c)
    tl = c.before()
    result, report, io, after = resume_views(c)
    op = w.of_tool(tl, "tool_call", "edit_file")[0]["tool_call_id"]
    out["single_write"] = {
        "pass_conditions": {
            "no_side_effect_after_the_interruption": before["files"]["log.py"] == w.short(w.text_digest(w.LOG))
            and "tool_result" not in w.kinds(tl),
            "the_authorization_was_still_valid": bool(w.of_tool(tl, "op_started", "edit_file"))
            and io.approvals == [],
            "content_exactly_once": c.g_count() == 1,
            "written_once_in_the_continuing_attempt": len(w.of_tool(after, "tool_result", "edit_file")) == 1
            and w.of_tool(after, "tool_result", "edit_file")[0]["tool_call_id"] == op,
        },
        "events_when_the_process_ended": events_view(tl),
        "disk_when_the_process_ended": before,
        "report": report,
        "events_after": events_view(after),
        "disk_after": disk(c),
        "result": result_view(result),
    }
    save("timelines/W5-1.md", timeline_md(
        "W5-1", "实际写入前终止再启动", c, tl, report, after, result_view(result),
        "- 写前摘要与写后内容摘要在 `op_started` 里；重启时磁盘仍是写前摘要，于是没有副作用，凭已记录的授权执行一次"))

    c2 = w.crash(tmp, "e-w5-1-round", "round", "before_write", nth=2)
    abc = lambda c: CLEAN([c.content(n) for n in ("a.py", "b.py", "c.py")])  # noqa: E731
    when_ended = abc(c2)
    result, report, io, after = resume_views(c2)
    out["second_of_three_writes"] = {
        "files_when_the_process_ended": when_ended,
        "files_after": abc(c2),
        "pass_conditions": {
            "the_first_write_is_not_repeated": "a.py" not in {
                t["path"] for p in w.of_tool(after, "op_started") for t in p["targets"]},
            "the_other_two_ran_once": [p["op_id"] for p in w.of_tool(after, "op_started")] == ["tc_0_1", "tc_0_2"],
            "two_results_recorded_the_first_was_recorded_before": len(w.of_tool(after, "tool_result")) == 2,
        },
        "report": report, "result": result_view(result),
        "events_after": events_view(after),
    }
    c3 = w.crash(tmp, "e-w5-1-fc", "append-fc", "before_write")
    result, report, io, after = resume_views(c3)
    out["function_calling_runner"] = {"content_exactly_once": c3.g_count() == 1,
                                      "approvals_asked": len(io.approvals), "result": result_view(result)}
    save("cases/W5-1.json", out)


# ---------------------------------------------------------------------------
# W5-2  ended after the write, before the result
# ---------------------------------------------------------------------------


def w5_2(tmp: Path) -> None:
    out: dict = {}
    c = w.crash(tmp, "e-w5-2", "append", "after_write")
    tl, before = c.before(), disk(c)
    result, report, io, after = resume_views(c)
    landed = w.text_digest(w.LOG.replace(w.SEARCH, w.APPEND))
    out["single_write"] = {
        "pass_conditions": {
            "the_write_had_landed": before["files"]["log.py"] == w.short(landed)
            and "tool_result" not in w.kinds(tl),
            "verified_by_digest_and_recorded": any("verified by digest" in x and "not repeated" in x for x in report)
            and any(r.get("recovered") for r in w.of_tool(after, "tool_result", "edit_file")),
            "never_repeated": w.of_tool(after, "op_started", "edit_file") == [],
            "content_exactly_once": c.g_count() == 1,
        },
        "events_when_the_process_ended": events_view(tl),
        "disk_when_the_process_ended": before,
        "report": report,
        "events_after": events_view(after),
        "disk_after": disk(c),
        "result": result_view(result),
    }
    save("timelines/W5-2.md", timeline_md(
        "W5-2", "写入后、完成事件前终止", c, tl, report, after, result_view(result),
        "- 磁盘上的摘要等于 `op_started` 里记录的“将要写入的内容”，补记完成，不重做"))

    c2 = w.crash(tmp, "e-w5-2-other", "append", "after_write")
    (c2.root / "log.py").write_text("x = 1\n", encoding="utf-8", newline="")
    kept = w.short(w.digest(c2.root / "log.py"))
    result, report, io, after = resume_views(c2)
    out["cannot_be_verified_pauses"] = {
        "the_file_now_holds": "x = 1 — neither the old content nor the intended one",
        "pass_conditions": {
            "nothing_overwritten_or_appended": w.short(w.digest(c2.root / "log.py")) == kept and c2.g_count() == 0,
            "not_repeated": w.of_tool(after, "op_started", "edit_file") == [],
            "conflict_reported": any("changed since the run last saw it" in x and "log.py" in x for x in report),
        },
        "report": report, "result": result_view(result),
    }

    c3 = w.crash(tmp, "e-w5-2-round", "round", "after_write", nth=2)
    abc = lambda c: CLEAN([c.content(n) for n in ("a.py", "b.py", "c.py")])  # noqa: E731
    when_ended = abc(c3)
    result, report, io, after = resume_views(c3)
    out["second_of_three_writes"] = {
        "files_when_the_process_ended": when_ended, "files_after": abc(c3),
        "pass_conditions": {
            "the_landed_write_is_recorded_once": len([r for r in w.of_tool(after, "tool_result") if r.get("recovered")]) == 1,
            "only_the_third_ran": len(w.of_tool(after, "op_started")) == 1,
        },
        "report": report, "result": result_view(result),
    }

    c4 = w.crash(tmp, "e-w5-2-fc", "append-fc", "after_write")
    result, report, io, after = resume_views(c4)
    out["function_calling_runner"] = {"content_exactly_once": c4.g_count() == 1,
                                      "never_repeated": w.of_tool(after, "op_started", "edit_file") == [],
                                      "result": result_view(result)}
    save("cases/W5-2.json", out)


# ---------------------------------------------------------------------------
# W5-3  result stored, checkpoint not updated
# ---------------------------------------------------------------------------


def w5_3(tmp: Path) -> None:
    out: dict = {}
    c = w.crash(tmp, "e-w5-3", "round", "before_checkpoint", nth=2)
    tl, before = c.before(), disk(c)
    results = [e["seq"] for e in tl if e["kind"] == "tool_result"]
    checkpoints = [e["payload"]["last_event_seq"] for e in tl if e["kind"] == "run_checkpoint"]
    result, report, io, after = resume_views(c)
    abc = lambda: CLEAN([c.content(n) for n in ("a.py", "b.py", "c.py")])  # noqa: E731
    out["second_of_three_writes"] = {
        "result_events_stored": results, "checkpoint_covers_seq": checkpoints,
        "pass_conditions": {
            "the_checkpoint_is_behind_the_result": len(results) == 2 and len(checkpoints) == 1 and checkpoints[0] < results[1],
            "progress_completed_from_the_events": any("event(s) after it were applied" in x for x in report)
            and any("completed steps (2)" in x for x in report),
            "each_operation_ran_once": abc() == ["A = 2\n", "B = 2\n", "C = 2\n"],
            "only_the_third_ran_now": len(w.of_tool(after, "op_started")) == 1,
            "spent_budget_not_given_back": (result.budget["used"]["tool_calls"], result.budget["used"]["model_calls"]) == (3, 2),
        },
        "events_when_the_process_ended": events_view(tl),
        "report": report,
        "events_after": events_view(after),
        "result": result_view(result),
    }
    save("timelines/W5-3.md", timeline_md(
        "W5-3", "完成事件已存、检查点未更新时终止", c, tl, report, after, result_view(result),
        "- a.py 的结果已被检查点覆盖；b.py 的结果在检查点之后，恢复时按事件补上；c.py 只有意图，执行一次"))

    c2 = w.crash(tmp, "e-w5-3-one", "append", "before_checkpoint")
    result, report, io, after = resume_views(c2)
    out["single_write_no_checkpoint_yet"] = {
        "pass_conditions": {
            "whole_log_replayed": any("whole log was replayed" in x for x in report),
            "content_exactly_once": c2.g_count() == 1,
            "not_repeated": w.of_tool(after, "op_started", "edit_file") == [],
            "spent_budget_not_given_back": result.budget["used"]["tool_calls"] == 1,
        },
        "report": report, "result": result_view(result),
    }
    save("cases/W5-3.json", out)


# ---------------------------------------------------------------------------
# W5-4  the user edited the same file; three kinds of git change
# ---------------------------------------------------------------------------


def w5_4(tmp: Path) -> None:
    out: dict = {}
    for point in ("before_write", "after_write", "before_checkpoint"):
        c = w.crash(tmp, f"e-w5-4-{point}", "append", point, three_kinds=True)
        tl = c.before()
        (c.root / "log.py").write_text(w.USER_EDIT, encoding="utf-8", newline="")
        before = disk(c, OTHERS)
        result, report, io, after = resume_views(c)
        after_disk = disk(c, OTHERS)
        out[f"ended_{point}"] = {
            "pass_conditions": {
                "conflict_reported": any("changed since the run last saw it" in x and "log.py" in x for x in report),
                "user_content_kept": c.content("log.py") == w.USER_EDIT,
                "staging_area_kept": after_disk["index"] == before["index"],
                "other_files_not_overwritten": after_disk["files"] == before["files"],
                "git_status_unchanged": after_disk["git_status"] == before["git_status"],
                "nothing_ran_over_the_users_edit": w.of_tool(after, "op_started", "edit_file") == [],
            },
            "disk_when_the_process_ended": before,
            "report": report,
            "disk_after": after_disk,
            "result": result_view(result),
        }
        save(f"timelines/W5-4-{point}.md", timeline_md(
            "W5-4", f"中断后用户编辑同一文件（终止点 {point}）", c, tl, report, after, result_view(result),
            "- 另预置三类 Git 变更：`staged.txt`（已暂存）、`unstaged.txt`（未暂存）、`untracked.txt`（未跟踪）"))

    c = w.crash(tmp, "e-w5-4-clean", "append", "before_checkpoint", three_kinds=True)
    result, report, io, after = resume_views(c)
    out["without_a_user_edit"] = {
        "pass_conditions": {
            "no_conflict": any("conflicts (0)" in x for x in report),
            "three_kinds_listed_and_left_alone": any("kept and not touched (3)" in x and "staged.txt (staged)" in x
                                                    and "untracked.txt (untracked)" in x for x in report),
            "content_exactly_once": c.g_count() == 1,
            "staging_area_kept": "M  staged.txt" in w.look(c.root, OTHERS)["git_status"],
        },
        "report": report, "result": result_view(result),
    }
    save("cases/W5-4.json", out)


# ---------------------------------------------------------------------------
# W5-5  approval pending; a shell command whose result is unknown
# ---------------------------------------------------------------------------


def w5_5(tmp: Path) -> None:
    out: dict = {}
    c = w.crash(tmp, "e-w5-5-plain", "approval", "waiting_approval")
    tl = c.before()
    result, io = w.plain_message(c.root, c.session, approval=ASK)
    out["plain_message_after_the_process_ended_waiting"] = {
        "never_authorized": "op_started" not in w.kinds(tl),
        "pass_conditions": {
            "the_plain_message_approved_nothing": c.digest("notes.txt") is None,
            "the_plain_message_started_a_new_task": result.run_id != c.run_id,
            "the_notice_names_the_command": any("/resume-task" in x and c.run_id in x for x in w.lines_of(io)),
        },
        "events_when_the_process_ended": events_view(tl),
        "what_the_plain_message_printed": CLEAN(w.about(io, "interrupted", "/resume-task")),
        "result": result_view(result),
    }
    save("timelines/W5-5-approval.md", timeline_md(
        "W5-5", "待审批时退出，之后输入一条普通消息", c, tl, w.lines_of(io), [], result_view(result),
        "- 日志里只有意图、没有开始记录：它从未获得授权；普通消息开的是新任务"))

    yes, no = w.crash(tmp, "e-w5-5-yes", "approval", "waiting_approval"), w.crash(tmp, "e-w5-5-no", "approval", "waiting_approval")
    refused_result, refused_report, refused_io, _ = resume_views(no, answers=[False], approval=ASK)
    allowed_result, allowed_report, allowed_io, _ = resume_views(yes, answers=[True], approval=ASK)
    out["resume_asks_again"] = {
        "answered_no": {"file_created": no.digest("notes.txt") is not None, "approvals_asked": len(refused_io.approvals),
                        "result": result_view(refused_result)},
        "answered_yes": {"file_created": yes.content("notes.txt") == w.NOTES, "approvals_asked": len(allowed_io.approvals),
                         "result": result_view(allowed_result)},
        "pass_conditions": {"asked_again_exactly_once": len(refused_io.approvals) == 1 and len(allowed_io.approvals) == 1,
                            "the_answer_decides": no.digest("notes.txt") is None and yes.content("notes.txt") == w.NOTES},
    }

    c = w.crash(tmp, "e-w5-5-shell", "shell", "after_shell")
    tl = c.before()
    original = w.of_tool(tl, "tool_call", "run_shell")[0]["tool_call_id"]
    result, report, io, after = resume_views(c, answers=[False], approval=w.SAME_SETTINGS["all"])
    not_rerun = {
        "pass_conditions": {
            "not_re_run_without_confirmation": w.of_tool(after, "op_started", "run_shell") == [],
            "one_explicit_question": len(io.confirms) == 1,
            "unknown_scope_carried": result.unresolved_changes == 1,
        },
        "report": report, "result": result_view(result),
    }
    c2 = w.crash(tmp, "e-w5-5-shell-yes", "shell", "after_shell")
    result, report, io, after = resume_views(c2, answers=[True], approval=w.SAME_SETTINGS["all"])
    started = w.of_tool(after, "op_started", "run_shell")
    out["shell_command_whose_result_is_unknown"] = {
        "events_when_the_process_ended": events_view(tl),
        "answered_no": not_rerun,
        "answered_yes": {
            "pass_conditions": {"ran_again_under_a_new_operation_id": len(started) == 1 and started[0]["op_id"] != original,
                                "one_result": len(w.of_tool(after, "tool_result", "run_shell")) == 1},
            "original_operation_id": original, "new_operation_id": started[0]["op_id"] if started else None,
            "result": result_view(result),
        },
    }
    save("timelines/W5-5-shell.md", timeline_md(
        "W5-5", "存在结果未知的 Shell 操作", c, tl, not_rerun["report"], w.after_resume(c), not_rerun["result"],
        "- 命令已执行但结果未记录：不自动重跑，只问一次；回答“否”就跳过"))

    # with the LangGraph checkpointer enabled, a plain message still approves nothing
    c3 = w.crash(tmp, "e-w5-5-cp", "approval", "waiting_approval", checkpointer=True)
    from aicoder.graph.checkpointer import get_checkpointer

    cp = get_checkpointer(str(tmp / "e-w5-5-cp-checkpoints.sqlite"))
    result, io = w.plain_message(c3.root, c3.session, checkpointer=cp, approval=ASK)
    again = w.CountingIO([False])
    again_result, _ = w.resume(c3.root, c3.session, io=again, approval=ASK)
    out["with_the_langgraph_checkpointer"] = {
        "pass_conditions": {"a_plain_message_approved_nothing": c3.digest("notes.txt") is None,
                            "resume_asked_again": len(again.approvals) == 1 and c3.digest("notes.txt") is None},
        "what_the_plain_message_printed": CLEAN(w.about(io, "/resume-task")),
    }

    root = w.workspace(tmp, "e-w5-5-same", {"a.py": "x = 1\n"})
    session = w.new_session()
    ran = []
    for _ in range(2):
        res = h.run(h.make_coder(root, ["Reading.\n" + h.read("a.py"), "Done."], session=session), "read a.py")
        ran.append(res.usage.tool_calls)
    ids = [e["payload"]["tool_call_id"] for e in h.events(root, session) if e["kind"] == "tool_call"]
    runs = [e.get("run_id") for e in h.events(root, session) if e["kind"] == "tool_call"]
    out["two_legitimate_identical_requests_in_one_session"] = {
        "tool_calls_executed_per_run": ran, "operation_ids": ids, "their_runs": runs,
        "note": "a CoT operation id is unique within its run (it carries the iteration); runs are told apart by run_id, "
                "and the guard and the journal only ever look at one run",
        "pass_conditions": {"both_ran": ran == [1, 1], "distinct_per_run": len(set(zip(runs, ids))) == 2},
        "a_guard_from_these_events_claims_nothing_new": not CheckpointGuard.from_events(
            h.events(root, session)).is_completed("read_file", {"path": "a.py"}, "call-next"),
    }
    save("cases/W5-5.json", out)


# ---------------------------------------------------------------------------
# H13  the workspace baseline and the shell diff
# ---------------------------------------------------------------------------


def h13(tmp: Path) -> None:
    out: dict = {}
    root = w.workspace(tmp, "e-h13", {**w.THREE_KINDS, "calc.py": "def add(a, b):\n    return a + b\n"})
    w.add_three_git_changes(root)
    before = wb.capture(str(root)).to_dict()
    script = ["Editing.\n" + w.edit("unstaged.txt", "u1", "u1\nedited by the agent")
              + w.edit("staged.txt", "s1", "s1\nedited by the agent"), "Done."]
    result = h.run(h.make_coder(root, script, approval=w.EDITS_OK, git=True, session="e-h13"), "touch the two text files")
    after = wb.capture(str(root)).to_dict()
    started = next(e["payload"] for e in h.events(root, "e-h13") if e["kind"] == "run_started")
    out["staged_unstaged_untracked"] = {
        "recorded_in_run_started": {"git": started.get("baseline", {}).get("git"), "head": bool(started.get("baseline", {}).get("head")),
                                    "user_dirty_paths": started.get("user_dirty_paths"),
                                    "staged": sorted((started.get("baseline") or {}).get("staged", {})),
                                    "unstaged": sorted((started.get("baseline") or {}).get("unstaged", {})),
                                    "untracked": sorted((started.get("baseline") or {}).get("untracked", {}))},
        "no_content_only_digests": not any(x in json.dumps(started.get("baseline")) for x in ("s1", "u1", "n0")),
        "the_run_changed": sorted(result.changed_files),
        "the_users_staging_is_kept": after["staged"]["staged.txt"]["index"] == before["staged"]["staged.txt"]["index"],
        "untracked_file_untouched": after["untracked"]["untracked.txt"] == before["untracked"]["untracked.txt"],
        "digests_before": CLEAN({k: {p: v["worktree"][:12] for p, v in before[k].items()} for k in ("staged", "unstaged", "untracked")}),
        "digests_after": CLEAN({k: {p: v["worktree"][:12] for p, v in after[k].items()} for k in ("staged", "unstaged", "untracked")}),
        "git_status_after": w.look(root, OTHERS)["git_status"],
    }

    root = w.workspace(tmp, "e-h13-echo", {"calc.py": "def add(a, b):\n    return a + b\n"})
    result = h.run(h.make_coder(root, ["Writing.\n" + w.shell("echo hi > out.txt"), "Done."], approval=h.ALL_COMMANDS), "run: echo")
    effects = [e for ev in h.events(root) if ev["kind"] == "tool_result"
               for e in (ev["payload"].get("tool_meta") or {}).get("effects", [])]
    out["shell_write_command"] = {
        "effects": CLEAN([{k: (v[:12] if k in ("before", "after") and v else v) for k, v in e.items()} for e in effects]),
        "changed_files": sorted(result.changed_files),
        "unresolved_changes_in_the_result": result.unresolved_changes,
        "status": f"{result.status} / {result.finish_reason}",
        "rule": "git 看到的差异记为真实效果；除 mkdir/touch 这类“整件事就是改工作区文件”的命令外，保留一条 unknown",
    }
    root = w.workspace(tmp, "e-h13-cd", {"calc.py": "def add(a, b):\n    return a + b\n"})
    (root / "sub").mkdir()
    result = h.run(h.make_coder(root, ["Going.\n" + w.shell("cd sub"), "Done."], approval=h.ALL_COMMANDS), "run: cd")
    finished = [e["payload"] for e in h.finished(root) if e["kind"] == "run_finished"]
    out["a_command_with_no_visible_effect"] = {
        "unresolved_changes_in_the_result": result.unresolved_changes,
        "unresolved_changes_in_run_finished": finished[0].get("unresolved_changes") if finished else None,
        "unmet": CLEAN(result.unmet),
        "before_w5_the_result_said": "unresolved_changes 0 — the empty ledger counted as false (see baseline.md item 4)",
    }
    save("cases/H13.json", out)


def identity(tmp: Path) -> None:
    root = w.workspace(tmp, "e-ids", {"a.py": "x = 1\n", "b.py": "y = 2\n"})
    h.run(h.make_coder(root, ["A.\n" + h.read("a.py"), "B.\n" + h.read("b.py"), "Done."], session="e-ids"), "read both")
    ids = [e["payload"]["tool_call_id"] for e in h.events(root, "e-ids") if e["kind"] == "tool_call"]
    out = {"cot_operation_ids_of_two_rounds": ids, "unique_per_call": len(set(ids)) == len(ids)}
    no_id = [{"event_id": "e1", "session_id": "s", "iteration": 0, "kind": "tool_call", "run_id": "r", "seq": 1,
              "payload": {"step_id": "s1", "tool_name": "search_files", "tool_input": {"regex": "x"}}},
             {"event_id": "e2", "session_id": "s", "iteration": 0, "kind": "tool_result", "run_id": "r", "seq": 2,
              "payload": {"step_id": "s1", "observation": "ok", "tool_meta": {"success": True}}}]
    from aicoder.events.serializer import event_from_dict

    guard = CheckpointGuard.from_events([event_from_dict(e) for e in no_id])
    out["events_without_ids"] = {"operations_claimed": guard.completed_count,
                                 "second_identical_request_would_be_skipped": guard.is_completed("search_files", {"regex": "x"})}
    save("cases/identity.json", out)


# ---------------------------------------------------------------------------
# commands, environment, raw test output
# ---------------------------------------------------------------------------


def commands(tmp: Path) -> None:
    from aicoder.commands import Commands
    from aicoder.main import main

    root = w.workspace(tmp, "e-cmd", {"log.py": w.LOG, "calc.py": "def add(a, b):\n    return a + b\n"})
    h.run(h.make_coder(root, ["Hello."], session="s-done"), "say hello", expect_change=False)
    crashed = w.crash_in(root, "append", "after_write", session="s-crash")
    coder, io = w.fresh(root, "s-new", ["Done."])
    coder.commands = Commands(io, coder)
    coder.commands.run("/tasks")
    tasks_lines = w.lines_of(io)
    coder.commands.run(f"/task-diff {crashed.run_id}")
    diff_lines = w.lines_of(io)[len(tasks_lines):]
    (crashed.root / "log.py").write_text("changed by the user\n", encoding="utf-8", newline="")
    coder.commands.run(f"/task-diff {crashed.run_id}")
    changed_lines = w.lines_of(io)[len(tasks_lines) + len(diff_lines):]
    proc = subprocess.run([sys.executable, "-m", "aicoder", "tasks", "--root", str(root)], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120, cwd=str(REPO))
    save("cases/commands.json", CLEAN({
        "slash_tasks": tasks_lines, "slash_task_diff": diff_lines, "slash_task_diff_after_a_user_edit": changed_lines,
        "aicoder_tasks": {"exit": proc.returncode, "lines": proc.stdout.splitlines()},
    }))


def environment() -> None:
    versions = {}
    for dist in ("langgraph", "pytest", "litellm", "GitPython"):
        versions[dist] = importlib.metadata.version(dist)
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, encoding="utf-8").stdout.strip()
    node = shutil.which("node")
    save("environment.json", {
        "platform": platform.platform(), "python": sys.version.split()[0], "packages": versions,
        "node": subprocess.run(["node", "--version"], capture_output=True, encoding="utf-8").stdout.strip() if node else "not found",
        "git": subprocess.run(["git", "--version"], capture_output=True, encoding="utf-8").stdout.strip(),
        "head": head,
    })


ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def tests_output() -> None:
    """The W5 test modules — with their real child processes."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider",
         "aicoder/tests/test_workspace_baseline.py", "aicoder/tests/test_checkpoint_recovery.py",
         "aicoder/tests/test_task_commands.py"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=1800,
    )
    save("w5_tests_output.txt", ANSI.sub("", proc.stdout + proc.stderr) + f"\nexit={proc.returncode}\n")


def sanitize_text_artifacts(*names: str) -> None:
    for name in names:
        path = HERE / name
        if path.exists():
            text = ANSI.sub("", path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n"))
            path.write_text(MASK(text), encoding="utf-8", newline="\n")
            leaks = [raw for raw, _token in w.private_pairs() if raw in path.read_text(encoding="utf-8")]
            assert not leaks, f"{name} would leak private paths: {leaks!r}"


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="w5-evidence-"))
    environment()
    w5_1(tmp)
    w5_2(tmp)
    w5_3(tmp)
    w5_4(tmp)
    w5_5(tmp)
    h13(tmp)
    identity(tmp)
    commands(tmp)
    tests_output()
    sanitize_text_artifacts("full_pytest_after_changes.txt", "tui_checks.txt", "ruff_gate.txt")
    print("cases:", sorted(p.name for p in (HERE / "cases").iterdir()))
    print("timelines:", sorted(p.name for p in (HERE / "timelines").iterdir()))


if __name__ == "__main__":
    main()
