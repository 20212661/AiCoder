"""W5 baseline probe — measures the behaviour that H13–H15 change.

Run from the repo root with the dev venv:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W5\\baseline_probe.py [output.json]

It reports; it does not assert.  Sections that need an API the tree does not
have yet (a workspace baseline, an operation journal, a recovery scan, the
task commands) say so instead of failing, so the same probe produces the
"before" column on the pre-W5 tree and the "after" column once W5 is in.

Only the model is scripted; tools, filesystem, graph, verifier, event store,
git and the RPC IO are the real implementations.  An interruption is a REAL
process ending: the probe starts the turn in a child process, and the child
ends itself hard (``os._exit(137)``, no cleanup, no terminal event) at one
of three points of a write —

    before_write   the tool decided to write, nothing on disk yet
    after_write    the bytes are on disk, no result event yet
    after_result   the result event is in the log, nothing recorded after it

— and then "restarts": a new process would do the same, a fresh coder on the
same workspace and session with a plain message.

Sections: baseline (what is known about the workspace before and after a
run), interruption (the three kill points, then a user edit), approval
(waiting for approval when the process ends; identity of tool calls),
commands (what exists for listing, diffing and resuming tasks).
Private paths are masked in the output.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import io as _io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W5 -> repo root
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from aicoder.approval import AutoApprovalSettings, ApprovalController  # noqa: E402
from aicoder.harness.result import RunResult  # noqa: E402
from aicoder.tests import run_harness as h  # noqa: E402
from aicoder.tests.conftest import FakeIO, make_tool_call_xml  # noqa: E402

try:  # the W5 API; absent on the pre-W5 tree
    from aicoder.workspace import baseline as baseline_module  # noqa: E402
except ImportError:  # pragma: no cover - the "before" column
    baseline_module = None
try:
    from aicoder.recovery import journal as journal_module  # noqa: E402
except ImportError:  # pragma: no cover - the "before" column
    journal_module = None

HARD_EXIT = 137
EDITS_OK = ApprovalController(AutoApprovalSettings(edit_files=True))
NOTES = "line one\nline two\n"
LOG = "def f():\n    return 1\n"
APPEND = "    return 1\n\n\ndef g():\n    return 2\n"
USER_EDIT = "def f():\n    return 1\n\n\n# edited by the user while the agent was down\n"


# ---------------------------------------------------------------------------
# masking / reporting helpers
# ---------------------------------------------------------------------------


def private_pairs() -> list[tuple[str, str]]:
    home = str(Path.home())
    pairs = [
        (sys.executable, "<python>"),
        (str(Path(getattr(sys, "_base_executable", sys.executable)).parent), "<sys-python>"),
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
        Path(root, rel).parent.mkdir(parents=True, exist_ok=True)
        Path(root, rel).write_text(content, encoding="utf-8", newline="")
    return root


def digest(path: Path) -> str | None:
    """sha256 of the bytes on disk, or None when the file is absent."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def short(value: str | None) -> str:
    return value[:12] if value else "-"


def digests(root: Path, names) -> dict:
    return {name: short(digest(root / name)) for name in names}


def status(root: Path) -> list[str]:
    return [line for line in h.git(root, "status", "--porcelain").splitlines() if line.strip()]


def staged_digest(root: Path, name: str) -> str | None:
    """sha256 of what the index holds for *name* (``git show :name``)."""
    out = subprocess.run(["git", "-C", str(root), "show", f":{name}"], capture_output=True)
    return hashlib.sha256(out.stdout).hexdigest()[:12] if out.returncode == 0 else None


# ---------------------------------------------------------------------------
# the child process: one scripted turn that ends hard at a chosen point
# ---------------------------------------------------------------------------


def shell(command: str) -> str:
    return make_tool_call_xml("run_shell", command=command)


CHILD = {
    "write": {"goal": "create notes.txt", "files": {}, "targets": ["notes.txt"],
              "script": ["Writing.\n" + h.write("notes.txt", NOTES), "Done."], "approval": "auto"},
    "append": {"goal": "add g() to log.py", "files": {"log.py": LOG}, "targets": ["log.py"],
               "script": ["Appending.\n" + h.edit("log.py", "    return 1\n", APPEND), "Done."],
               "approval": "auto"},
    "shell": {"goal": "make made.txt", "files": {}, "targets": ["made.txt"],
              "script": ["Touching.\n" + shell("touch made.txt"), "Done."], "approval": "auto"},
    "approval": {"goal": "create notes.txt", "files": {}, "targets": ["notes.txt"],
                 "script": ["Writing.\n" + h.write("notes.txt", NOTES), "Done."], "approval": "ask"},
}


class QuietIO(FakeIO):
    """A FakeIO that writes nothing to the real stdout (child processes)."""


def child_main(argv: list[str]) -> int:
    # invoked as: <probe> --child <root> <session> <point> <scenario> [<checkpoint db>]
    root, session, point, scenario = argv[2:6]
    db = argv[6] if len(argv) > 6 else ""
    spec = CHILD[scenario]
    approval = EDITS_OK if spec["approval"] == "auto" else ApprovalController(AutoApprovalSettings())
    coder = h.make_coder(root, spec["script"], approval=approval, session=session, io=QuietIO())
    # Pre-W5 there are no fault points in the code; the child ends itself at
    # the same three places by wrapping the one write path and the one
    # append path every tool and event goes through.
    if point in ("before_write", "after_write"):
        real_write = coder.io.write_text

        def write_text(filename, content, _real=real_write):
            if point == "before_write":
                os._exit(HARD_EXIT)
            _real(filename, content)
            os._exit(HARD_EXIT)

        coder.io.write_text = write_text
    if point == "after_shell":
        # the command ran; the process ends before its result is recorded
        import aicoder.tools.handlers.run_shell_handler as handler_module

        real_run = handler_module.run_session_command

        def run_session_command(session, command, timeout, root, _real=real_run):
            _real(session, command, timeout, root)
            os._exit(HARD_EXIT)

        handler_module.run_session_command = run_session_command
    if point == "after_result":
        from aicoder.events.store import AgentEventStore

        real_append = AgentEventStore.append

        def append(self, *, iteration, kind, payload=None):
            record = real_append(self, iteration=iteration, kind=kind, payload=payload)
            if kind in ("tool_result", "tool_error"):
                os._exit(HARD_EXIT)  # the result is in the log; nothing after it
            return record

        AgentEventStore.append = append
    if scenario == "approval" and not db:
        # ends while waiting for the user's approval
        coder.io.request_structured_approval = lambda *_a, **_k: os._exit(HARD_EXIT)
    if db:
        os.environ["AICODER_LANGGRAPH_CHECKPOINT"] = "1"
        from aicoder.agent_runtime import AgentRuntime
        from aicoder.graph.checkpointer import get_checkpointer
        from aicoder.harness.completion import TaskSpec

        with prompt_patches():
            AgentRuntime(coder, checkpointer=get_checkpointer(db)).run_turn(TaskSpec(goal=spec["goal"]))
    else:
        h.run(coder, spec["goal"])
    sys.stdout.flush()
    return 0


def prompt_patches():
    """The system prompt is not what is measured; keep it tiny (what
    ``run_harness.run`` does) for the paths that drive ``AgentRuntime``
    directly."""
    from contextlib import ExitStack

    stack = ExitStack()
    for name, value in (("build_system_messages", [{"role": "system", "content": "sys"}]),
                        ("build_chat_files_messages", []), ("build_mode_messages", [])):
        patcher = patch(f"aicoder.coders.message_builder.{name}")
        stack.enter_context(patcher).return_value = value
    return stack


def start_and_end(root: Path, session: str, point: str, scenario: str, db: str = "") -> int:
    """Run the turn in a child process and return how the child ended."""
    env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--child",
         str(root), session, point, scenario, db],
        capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=180,
    )
    if proc.returncode not in (HARD_EXIT, 0):
        sys.stderr.write(mask(proc.stderr[-2000:]))
    return proc.returncode


# ---------------------------------------------------------------------------
# what is on disk and in the log
# ---------------------------------------------------------------------------


def brief(event: dict) -> dict:
    kind, payload = event.get("kind"), event.get("payload") or {}
    info: dict = {}
    if kind in ("run_started", "run_finished"):
        info["run_id"] = payload.get("run_id")
    if kind == "run_finished":
        info["status"] = f"{payload.get('status')}/{payload.get('finish_reason')}"
    if kind in ("tool_call", "tool_result", "tool_error", "op_started", "tool_skipped", "checkpoint_skip"):
        meta = payload.get("tool_meta") or {}
        info["tool"] = payload.get("tool_name") or payload.get("tool") or meta.get("tool_name") or ""
        if payload.get("tool_call_id") or payload.get("op_id"):
            info["op"] = payload.get("tool_call_id") or payload.get("op_id")
        targets = payload.get("targets")
        if targets:
            info["targets"] = [{k: (short(v) if k in ("before", "content") and v else v) for k, v in t.items()}
                               for t in targets]
        effects = payload.get("effects") or meta.get("effects")
        if effects:
            info["effects"] = [
                {k: (short(v) if k in ("before", "after") and v else v) for k, v in e.items()}
                for e in effects
            ]
    return info


def state_of(root: Path, session: str, targets: list[str]) -> dict:
    events = h.events(root, session)
    return {
        "events": [{"seq": e.get("seq"), "kind": e["kind"], **brief(e)} for e in events],
        "targets": digests(root, targets),
        "git_status": status(root),
        "terminal_events": len(h.finished(root, session)),
    }


def resume_command(root: Path, session: str, approval) -> dict | None:
    """The explicit command, on the same workspace: a fresh coder whose
    ``resume_task`` reads the log and continues the interrupted task.  Absent
    on a tree without it (the "before" column)."""
    try:
        from aicoder.agent_runtime import AgentRuntime
    except ImportError:  # pragma: no cover
        return None
    if not hasattr(AgentRuntime, "resume_task"):
        return {"available": False}
    io = FakeIO()
    coder = h.make_coder(root, ["Done."], approval=approval, session=session, io=io)
    with prompt_patches():
        result = AgentRuntime(coder).resume_task()
    lines = [line[:220] for line in io.outputs + io.warnings + io.errors if line]
    return {
        "available": True,
        "status": result.status if result else None,
        "finish_reason": result.finish_reason if result else None,
        "changed_files": sorted(result.changed_files) if result else [],
        "report": [line for line in lines if not line.startswith(("Done.", "done", "usage:", "[run]"))],
    }


def restart(root: Path, session: str, message: str = "please continue", *, db: str = "",
            old_run_id: str = "", script: list[str] | None = None, then_resume=None) -> dict:
    """A new process on the same workspace and session, with a plain message.
    Nothing of the interrupted run is carried over except what is on disk.
    With *then_resume* (an approval controller) it then runs the explicit
    resume command as well, and reports both."""
    io = FakeIO()
    coder = h.make_coder(root, script or ["Done."], approval=EDITS_OK, session=session, io=io)
    registered = ""
    if old_run_id:
        # the resumed graph addresses its coder by the OLD run id
        from aicoder.graph.state import register_coder
        register_coder(old_run_id, coder)
        registered = old_run_id
    pending = None
    try:
        if db:
            from aicoder.agent_runtime import AgentRuntime
            from aicoder.graph.checkpointer import get_thread_config, get_checkpointer
            from aicoder.harness.completion import TaskSpec

            runtime = AgentRuntime(coder, checkpointer=get_checkpointer(db))
            with prompt_patches():
                result = runtime.run_turn(TaskSpec(goal=message))
            pending = [t.name for t in runtime.graph.get_state(get_thread_config(session)).tasks]
        else:
            result = h.run(coder, message)
    finally:
        if registered:
            from aicoder.graph.state import unregister_coder
            unregister_coder(registered)
    lines = [line[:160] for line in io.outputs + io.warnings + io.errors if line]
    return {
        "message": message,
        "status": result.status, "finish_reason": result.finish_reason,
        "reason": result.reason, "error": result.error[:200],
        "changed_files": sorted(result.changed_files),
        "unresolved_changes": result.unresolved_changes,
        "io_lines": lines,
        "lines_about_the_interrupted_run": [
            line for line in lines
            if any(word in line.lower() for word in ("interrupt", "中断", "resume", "恢复", "conflict", "冲突"))
        ],
        "pending_graph_tasks_after": pending,
        "then_resume_task": resume_command(root, session, then_resume) if then_resume is not None else None,
    }


def new_session() -> str:
    import uuid

    return f"w5-probe-{uuid.uuid4().hex[:10]}"


# ---------------------------------------------------------------------------
# baseline (H13)
# ---------------------------------------------------------------------------


def baseline_sections(tmp: Path) -> dict:
    out: dict = {}
    names = ["staged.txt", "unstaged.txt", "untracked.txt", "calc.py"]

    def three_kinds():
        root = workdir(tmp, "base-three")
        h.init_git(root, {"calc.py": "def add(a, b):\n    return a + b\n", "staged.txt": "s0\n",
                          "unstaged.txt": "u0\n"})
        Path(root, "staged.txt").write_text("s1\n", encoding="utf-8", newline="")
        h.git(root, "add", "staged.txt")
        Path(root, "unstaged.txt").write_text("u1\n", encoding="utf-8", newline="")
        Path(root, "untracked.txt").write_text("n0\n", encoding="utf-8", newline="")
        before = {"worktree": digests(root, names), "index": {"staged.txt": short(staged_digest(root, "staged.txt"))},
                  "git_status": status(root)}
        script = ["Editing.\n" + h.edit("unstaged.txt", "u1", "u1\nedited by the agent")
                  + h.edit("staged.txt", "s1", "s1\nedited by the agent"), "Done."]
        # git=True: the coder carries the workspace's repository, as in
        # production (the pre-W5 tree never looked at it either way)
        coder = h.make_coder(root, script, approval=EDITS_OK, git=True)
        result = h.run(coder, "touch the two text files")
        events = h.events(root)
        after = {"worktree": digests(root, names), "index": {"staged.txt": short(staged_digest(root, "staged.txt"))},
                 "git_status": status(root)}
        started = events[0].get("payload") or {}
        return {
            "before": before, "after": after,
            "run_started_payload_keys": sorted(started),
            "run_started_records_the_users_dirty_files": {
                name: sorted((started.get("baseline") or {}).get(name, {}))
                for name in ("staged", "unstaged", "untracked")
            } if started.get("baseline") else None,
            "changed_files": {p: short(d) for p, d in result.changed_files.items()},
            "status": result.status,
            "events_carrying_a_digest_of_the_users_files": [
                e["kind"] for e in events
                if any(d and d in json.dumps(e) for d in before["worktree"].values())
            ],
            "api": {"workspace_baseline": baseline_module is not None},
        }

    def shell_change():
        root = workdir(tmp, "base-shell")
        h.init_git(root, {"calc.py": "def add(a, b):\n    return a + b\n"})  # a repository: a diff can be seen
        before = digests(root, ["made.txt"])
        coder = h.make_coder(root, ["Touching.\n" + shell("touch made.txt"), "Done."], approval=EDITS_OK, git=True)
        result = h.run(coder, "make made.txt")
        effects = [e for ev in h.events(root) if ev["kind"] in ("tool_result", "tool_error")
                   for e in (ev["payload"].get("tool_meta") or {}).get("effects", [])]
        return {
            "file_exists_after": digest(root / "made.txt") is not None,
            "effects_reported": effects,
            "ledger_changed_files": sorted(result.changed_files),
            "ledger_unresolved_after": coder.touched.unresolved,
            "unresolved_changes_in_the_result": result.unresolved_changes,
            "status": result.status, "finish_reason": result.finish_reason, "reason": result.reason,
            "run_started_payload_keys": sorted((h.events(root)[0].get("payload") or {})),
            "baseline_in_run_started": (h.events(root)[0].get("payload") or {}).get("baseline") is not None,
        }

    def progress_records():
        root = workdir(tmp, "base-progress", {"calc.py": "def add(a, b):\n    return a + b\n"})
        coder = h.make_coder(root, ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."],
                             approval=EDITS_OK)
        h.run(coder, "touch calc.py")
        kinds = sorted({e["kind"] for e in h.events(root)})
        checkpoints = [e["payload"] for e in h.events(root) if e["kind"] == "run_checkpoint"]
        return {"event_kinds_of_a_run_with_one_write": kinds,
                "a_progress_or_checkpoint_record": [k for k in kinds if "checkpoint" in k],
                "checkpoints_after_one_write": len(checkpoints),
                "the_checkpoint_names_the_event_it_covers": [c.get("last_event_seq") for c in checkpoints],
                "journal_api": journal_module is not None}

    section(out, "staged, unstaged and untracked files before and after a run", three_kinds)
    section(out, "a shell command that writes a file", shell_change)
    section(out, "what records the progress of a run", progress_records)
    return out


# ---------------------------------------------------------------------------
# interruption (H14) — the three kill points, then a user edit (W5-4)
# ---------------------------------------------------------------------------


def kill_case(tmp: Path, scenario: str, point: str, name: str,
              extra: dict[str, str] | None = None, db: str = "") -> tuple[Path, str, dict]:
    root = workdir(tmp, name, {**CHILD[scenario]["files"], **(extra or {})})
    h.init_git(root, {"keep.py": "KEEP = 1\n"})
    session = new_session()
    code = start_and_end(root, session, point, scenario, db)
    return root, session, {"child_exit_code": code, "ended_hard": code == HARD_EXIT,
                           **state_of(root, session, CHILD[scenario]["targets"])}


def interruption_sections(tmp: Path) -> dict:
    out: dict = {}
    points = [("before_write", "W5-1"), ("after_write", "W5-2"), ("after_result", "W5-3")]

    for point, case in points:
        def one(point=point, case=case):
            root, session, after_kill = kill_case(tmp, "append", point, f"kill-{point}")
            plain = restart(root, session)
            # a second copy of the same interruption: the model knows nothing
            # about the run that ended, so it repeats its last action
            root2, session2, _ = kill_case(tmp, "append", point, f"kill-{point}-repeat")
            repeated = restart(root2, session2, "do it", script=["Again.\n" + CHILD["append"]["script"][0], "Done."])
            # a third copy: the explicit command, given to the next process
            root3, session3, _ = kill_case(tmp, "append", point, f"kill-{point}-resume")
            resumed = resume_command(root3, session3, EDITS_OK)
            return {
                "case": case,
                "after_the_process_ended": after_kill,
                "content_is_the_original": after_kill["targets"]["log.py"] == short(digest_lf(LOG)),
                "content_is_the_appended_version": (
                    after_kill["targets"]["log.py"] == short(digest_of(APPEND_RESULT))
                ),
                "after_a_plain_message": plain,
                "content_after_a_plain_message": digests(root, CHILD["append"]["targets"]),
                "when_the_model_repeats_its_last_action": {
                    "g_count_on_disk": (root2 / "log.py").read_text(encoding="utf-8").count("def g("),
                    "status": repeated["status"],
                    "changed_files": repeated["changed_files"],
                },
                "after_the_resume_command": {
                    "g_count_on_disk": (root3 / "log.py").read_text(encoding="utf-8").count("def g("),
                    "content_is_the_appended_version": (
                        short(digest(root3 / "log.py")) == short(digest_of(APPEND_RESULT))),
                    "result": resumed,
                },
            }
        section(out, f"{case}: the process ends {point.replace('_', ' ')}", one)

    def user_edit():
        # W5-4: the write landed, the process ended before the result; while
        # it is down the user edits the same file and the three kinds of git
        # change are waiting; what does a restart do with them?
        root, session, after_kill = kill_case(
            tmp, "append", "after_write", "kill-user-edit", {"unstaged.txt": "u0\n"})
        Path(root, "staged.txt").write_text("s1\n", encoding="utf-8", newline="")
        h.git(root, "add", "staged.txt")                      # staged: new file in the index
        Path(root, "unstaged.txt").write_text("u1\n", encoding="utf-8", newline="")  # unstaged: tracked, edited
        Path(root, "untracked.txt").write_text("n0\n", encoding="utf-8", newline="")  # untracked
        (root / "log.py").write_text(USER_EDIT, encoding="utf-8", newline="")
        others = ["staged.txt", "unstaged.txt", "untracked.txt", "keep.py"]

        def look() -> dict:
            return {"targets": digests(root, ["log.py"]), "others": digests(root, others),
                    "index": {name: short(staged_digest(root, name)) for name in others},
                    "git_status": status(root)}

        before = look()
        resumed = restart(root, session)
        after_plain = look()
        explicit = resume_command(root, session, EDITS_OK)
        after = look()
        report = (explicit or {}).get("report") or []
        return {
            "before_restart": before, "after_a_plain_message": resumed, "after_restart": after,
            "user_content_kept": after["targets"] == before["targets"],
            "other_files_kept": after["others"] == before["others"],
            "index_kept": after["index"] == before["index"],
            "unchanged_by_the_plain_message": after_plain == before,
            "conflict_reported_by_the_resume_command": [
                line for line in report if "changed since the run last saw it" in line],
            "resume_command_report": report,
        }
    section(out, "W5-4: the user edits the same file while the agent is down", user_edit)

    def shell_unknown():
        root, session, after_kill = kill_case(tmp, "shell", "after_shell", "kill-shell")
        # were the system to re-run `touch made.txt` on its own, the file
        # would come back after it is removed here
        (root / "made.txt").unlink()
        resumed = restart(root, session)
        explicit = resume_command(root, session, ALL_COMMANDS)
        return {
            "after_the_process_ended": after_kill,
            "after_a_plain_message": resumed,
            "file_created_by_the_plain_message": digest(root / "made.txt") is not None,
            "after_the_resume_command_without_an_answer": {
                "file_created": digest(root / "made.txt") is not None,
                "report": (explicit or {}).get("report"),
            },
        }
    section(out, "a shell command whose result is unknown", shell_unknown)
    return out


ALL_COMMANDS = ApprovalController(AutoApprovalSettings(execute_all_cmds=True))
ASK = ApprovalController(AutoApprovalSettings())


APPEND_RESULT = LOG.replace("    return 1\n", APPEND)


def digest_lf(text: str) -> str:
    """sha256 of the text as written with LF line endings (newline="")."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_of(text: str) -> str:
    """sha256 of the bytes a text-mode write lands on this OS."""
    return hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# approval (W5-5)
# ---------------------------------------------------------------------------


def approval_sections(tmp: Path) -> dict:
    out: dict = {}

    def waiting_blocking():
        root, session, after = kill_case(tmp, "approval", "approval", "wait-blocking")
        resumed = restart(root, session)
        explicit = resume_command(root, session, ASK)
        return {
            "ended_while_waiting": after,
            "file_exists_after_restart": digest(root / "notes.txt") is not None,
            "after_a_plain_message": resumed,
            "after_the_resume_command_unanswered": {
                "file_created": digest(root / "notes.txt") is not None,
                "report": (explicit or {}).get("report"),
            },
        }
    section(out, "ends while waiting for approval (blocking prompt); plain message afterwards", waiting_blocking)

    def waiting_checkpointer():
        db = str(tmp / "cp.sqlite")
        root, session, after = kill_case(tmp, "approval", "interrupt", "wait-checkpointer", db=db)
        run_id = next((e["payload"].get("run_id") for e in h.events(root, session)
                       if e["kind"] == "run_started"), "")
        resumed = restart(root, session, db=str(db), old_run_id=run_id)
        return {
            "how_the_run_ended": {"exit_code": after["child_exit_code"],
                                  "terminal_events": after["terminal_events"],
                                  "last_event": after["events"][-1]},
            "after_a_plain_message": resumed,
            "file_created_by_the_plain_message": digest(root / "notes.txt") is not None,
            "the_approval_was": ("granted by the plain message (Command(resume=True)) — the write ran"
                                 if digest(root / "notes.txt") is not None else "not granted"),
        }
    section(out, "ends while waiting for approval (LangGraph interrupt); plain message afterwards",
            waiting_checkpointer)

    def call_identity():
        from aicoder.events.types import AgentEventRecord
        from aicoder.recovery.checkpoint_guard import CheckpointGuard

        def ev(i, iteration, kind, payload):
            return AgentEventRecord(event_id=f"e{i}", session_id="s", iteration=iteration, kind=kind, payload=payload)

        # the same legitimate request twice in one session, events without ids
        no_id = [
            ev(1, 0, "tool_call", {"step_id": "s1", "tool_name": "search_files", "tool_input": {"regex": "x"}}),
            ev(2, 0, "tool_result", {"step_id": "s1", "observation": "ok", "tool_meta": {"success": True}}),
        ]
        guard = CheckpointGuard.from_events(no_id)
        second_legit_call_skipped = guard.is_completed("search_files", {"regex": "x"})

        # what ids two CoT rounds really get
        root = workdir(tmp, "ids", {"a.py": "x = 1\n", "b.py": "y = 2\n"})
        from aicoder.rpc_io import JsonRpcIO

        rpc = JsonRpcIO(reader=_io.StringIO(), writer=_io.StringIO())
        coder = h.make_coder(root, ["A.\n" + h.read("a.py"), "B.\n" + h.read("b.py"), "Done."])
        coder.io = rpc
        h.run(coder, "read both")
        notes = [json.loads(line) for line in rpc.writer.getvalue().splitlines() if line.strip()]
        call_ids = [n["params"]["call_id"] for n in notes if n.get("method") == "tool/call_started"]
        # two rounds whose calls carry the SAME id (what `tc_0` in every round
        # used to mean): a guard keyed by id cannot tell them apart — which
        # is why real ids carry the iteration
        colliding = [ev(1, 0, "tool_call", {"step_id": "s1", "tool_name": "read_file", "tool_input": {"path": "a.py"},
                                            "tool_call_id": "tc_0"}),
                     ev(2, 0, "tool_result", {"step_id": "s1", "observation": "x", "tool_meta": {"success": True},
                                              "tool_call_id": "tc_0"}),
                     ev(3, 1, "tool_call", {"step_id": "s2", "tool_name": "read_file", "tool_input": {"path": "b.py"},
                                            "tool_call_id": "tc_0"}),
                     ev(4, 1, "tool_result", {"step_id": "s2", "observation": "y", "tool_meta": {"success": True},
                                              "tool_call_id": "tc_0"})]
        guard2 = CheckpointGuard.from_events(colliding)
        return {
            "ids_of_two_cot_rounds": call_ids,
            "cot_ids_unique_per_call": len(set(call_ids)) == len(call_ids),
            "second_identical_request_skipped_by_a_guard_without_ids": second_legit_call_skipped,
            "same_id_in_two_rounds_cannot_be_told_apart": guard2.is_completed("read_file", {"path": "b.py"}, "tc_0"),
            "guard_completed_count_for_the_colliding_ids": guard2.completed_count,
        }
    section(out, "identity of tool calls", call_identity)

    def two_identical_requests():
        # two runs in one session, each asking for the same read: both execute today
        root = workdir(tmp, "same", {"a.py": "x = 1\n"})
        session = new_session()
        executed = []
        for _ in range(2):
            coder = h.make_coder(root, ["Reading.\n" + h.read("a.py"), "Done."], session=session)
            result = h.run(coder, "read a.py")
            executed.append(result.usage.tool_calls)
        return {"tool_calls_executed_per_run": executed, "both_executed": executed == [1, 1]}
    section(out, "two legitimate identical requests in one session", two_identical_requests)
    return out


# ---------------------------------------------------------------------------
# commands (H15)
# ---------------------------------------------------------------------------


def command_sections() -> dict:
    from aicoder.commands import Commands

    from aicoder.main import get_parser

    names = [attr[4:].replace("_", "-") for attr in dir(Commands) if attr.startswith("cmd_")]
    text = get_parser().format_help()
    wanted = {"list tasks": "tasks" in names, "task diff": "task-diff" in names,
              "resume by task": "resume-task" in names, "aicoder tasks subcommand": "tasks" in text}
    return {"commands": sorted(names), "wanted": wanted,
            "missing": sorted(k for k, v in wanted.items() if not v)}


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def environment() -> dict:
    versions = {}
    for dist in ("langgraph", "pytest", "litellm", "GitPython"):
        try:
            versions[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            versions[dist] = "not installed"
    node = shutil.which("node")
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, encoding="utf-8")
    return {"platform": platform.platform(), "python": sys.version.split()[0],
            "node": subprocess.run(["node", "--version"], capture_output=True, encoding="utf-8").stdout.strip()
            if node else "not found",
            "packages": versions, "head": head.stdout.strip()}


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        sys.exit(child_main(sys.argv))
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "baseline_probe_output.json"
    tmp = Path(tempfile.mkdtemp(prefix="w5-baseline-"))
    out: dict = {"environment": environment()}
    with patch("time.sleep", lambda _s: None):  # no real retry delays in the children's parents
        out["baseline"] = baseline_sections(tmp)
        out["interruption"] = interruption_sections(tmp)
        out["approval"] = approval_sections(tmp)
    out["commands"] = command_sections()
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
