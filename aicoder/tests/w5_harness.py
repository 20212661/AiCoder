"""Shared helpers of the W5 test modules and the W5 evidence script (not a test module itself).

An interruption here is a REAL process ending.  ``crash()`` starts one
scripted turn in a child process (``python -m aicoder.tests.w5_harness …``)
and the child ends itself hard at a named fault point — ``os._exit(137)``, no
cleanup, no terminal event — so what is on disk and in the event log is
exactly what a crash leaves behind.  ``resume()`` is what the next process
does on the same workspace: a fresh coder, the log read back from disk, and
``AgentRuntime.resume_task``.  Only the model is scripted; tools, filesystem,
graph, verifier, event store and git are the real implementations.

Fault points (``AICODER_FAULT``; see ``recovery/journal.py``), i.e. the three
places of the stage's timeline plus the two waits:

    before_write        the tool decided to write — nothing on disk yet
    after_write         the bytes are on disk — no result event yet
    before_checkpoint   the result event is stored — the checkpoint is not
    after_shell         the command ran — its result was never recorded
    waiting_approval    the run is waiting for the user's approval
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from aicoder.approval import AutoApprovalSettings, ApprovalController
from aicoder.tests import run_harness as h
from aicoder.tests.conftest import FakeIO, make_tool_call_xml

REPO = Path(__file__).resolve().parents[2]
HARD_EXIT = 137

#: test name -> value of ``AICODER_FAULT`` that ends the process there
POINTS = {
    "before_write": "w5_before_write",
    "after_write": "w5_after_write",
    "before_checkpoint": "w5_before_checkpoint",
    "after_shell": "w5_after_shell",
    "waiting_approval": "w5_waiting_approval",
}

EDITS_OK = ApprovalController(AutoApprovalSettings(edit_files=True))

NOTES = "line one\nline two\n"
LOG = "def f():\n    return 1\n"
SEARCH = "    return 1\n"
APPEND = "    return 1\n\n\ndef g():\n    return 2\n"
USER_EDIT = "def f():\n    return 1\n\n\n# edited by the user while the agent was down\n"


def edit(path, search, replace) -> str:
    return h.edit(path, search, replace)


def write(path, content) -> str:
    return h.write(path, content)


def shell(command: str) -> str:
    return make_tool_call_xml("run_shell", command=command)


def _edit_value(path: str, name: str, old: str, new: str) -> str:
    return edit(path, f"{name} = {old}", f"{name} = {new}")


#: The scripted turns.  ``files`` are committed before the turn starts,
#: ``targets`` are the files a case looks at afterwards.  ``approval``:
#: ``auto`` edits need no confirmation, ``ask`` they do, ``all`` every shell
#: command runs (the shell scenario needs the redirect tier).
SCENARIOS = {
    "write": {"goal": "create notes.txt", "files": {}, "targets": ["notes.txt"], "approval": "auto",
              "script": ["Writing.\n" + write("notes.txt", NOTES), "Done."]},
    "append": {"goal": "add g() to log.py", "files": {"log.py": LOG}, "targets": ["log.py"], "approval": "auto",
               "script": ["Appending.\n" + edit("log.py", SEARCH, APPEND), "Done."]},
    "shell": {"goal": "make made.txt", "files": {}, "targets": ["made.txt"], "approval": "all",
              "script": ["Writing.\n" + shell("echo started > made.txt"), "Done."]},
    "round": {"goal": "bump a, b and c", "files": {"a.py": "A = 1\n", "b.py": "B = 1\n", "c.py": "C = 1\n"},
              "targets": ["a.py", "b.py", "c.py"], "approval": "auto",
              "script": ["Editing all.\n" + _edit_value("a.py", "A", 1, 2) + _edit_value("b.py", "B", 1, 2)
                         + _edit_value("c.py", "C", 1, 2), "Done."]},
    "approval": {"goal": "create notes.txt", "files": {}, "targets": ["notes.txt"], "approval": "ask",
                 "script": ["Writing.\n" + write("notes.txt", NOTES), "Done."]},
}

APPROVALS = {
    "auto": EDITS_OK,
    "ask": ApprovalController(AutoApprovalSettings()),
    "all": h.ALL_COMMANDS,
}
#: The same tiers for the process that continues the task: the permission
#: step is evaluated by the CURRENT settings, so a test that wants "asked
#: again" must still be in the tier that asks.
SAME_SETTINGS = {"auto": EDITS_OK, "ask": APPROVALS["ask"], "all": h.ALL_COMMANDS}


class QuietIO(FakeIO):
    """Prints nothing: a child process reports through files, not stdout."""


class CountingIO(FakeIO):
    """A FakeIO that remembers every approval it asked for."""

    def __init__(self, answers=()):
        super().__init__(confirm_answers=list(answers))
        self.approvals: list[str] = []
        self.confirms: list[str] = []

    def request_structured_approval(self, kind, desc, preview):
        self.approvals.append(desc.split("\n", 1)[0])
        return super().request_structured_approval(kind, desc, preview)

    def confirm_ask(self, question, **kw):
        self.confirms.append(question.split("\n", 1)[0])
        return super().confirm_ask(question, **kw)


def prompt_patches():
    """The system prompt is not what is measured; keep it tiny for the paths
    that drive ``AgentRuntime`` directly (what ``run_harness.run`` does)."""
    from contextlib import ExitStack

    stack = ExitStack()
    for name, value in (("build_system_messages", [{"role": "system", "content": "sys"}]),
                        ("build_chat_files_messages", []), ("build_mode_messages", [])):
        patcher = patch(f"aicoder.coders.message_builder.{name}")
        stack.enter_context(patcher).return_value = value
    return stack


def child(argv: list[str]) -> int:
    """``python -m aicoder.tests.w5_harness <root> <session> <scenario>[-fc] <fault> [<checkpoint db>]``

    ``-fc`` runs the same script through the Function Calling runner."""
    root, session, scenario = argv[1:4]
    db = argv[5] if len(argv) > 5 else ""
    base, _, fc = scenario.partition("-fc")
    spec = SCENARIOS[base]
    # git=True: like production, the coder carries the workspace's repository,
    # so the run records the baseline of the user's uncommitted files
    coder = h.make_coder(root, spec["script"], approval=APPROVALS[spec["approval"]], session=session, io=QuietIO(),
                         git=True)
    goal = spec["goal"]
    if fc:
        import litellm

        coder.main_model.capabilities.supports_tools = True
        scripted = h.ScriptedFC(FC_RESPONSES[base])
        with patch.object(litellm, "completion", scripted):
            h.run(coder, goal)
    elif db:
        os.environ["AICODER_LANGGRAPH_CHECKPOINT"] = "1"
        from aicoder.agent_runtime import AgentRuntime
        from aicoder.graph.checkpointer import get_checkpointer
        from aicoder.harness.completion import TaskSpec

        with prompt_patches():
            AgentRuntime(coder, checkpointer=get_checkpointer(db)).run_turn(TaskSpec(goal=goal))
    else:
        h.run(coder, goal)
    sys.stdout.flush()
    return 0


#: The same turns, scripted for the Function Calling runner.
FC_RESPONSES = {
    "append": [("Appending.", [("edit_file", {"path": "log.py", "search": SEARCH, "replace": APPEND})]),
               ("Done.", [])],
    "round": [("Editing all.", [("edit_file", {"path": "a.py", "search": "A = 1", "replace": "A = 2"}),
                                ("edit_file", {"path": "b.py", "search": "B = 1", "replace": "B = 2"}),
                                ("edit_file", {"path": "c.py", "search": "C = 1", "replace": "C = 2"})]),
              ("Done.", [])],
}


# ---------------------------------------------------------------------------
# workspaces
# ---------------------------------------------------------------------------


def new_session() -> str:
    return f"w5-{uuid.uuid4().hex[:10]}"


def workspace(base: Path, name: str, files: dict[str, str] | None = None, *, git: bool = True) -> Path:
    """A committed git repository (an independent temporary one) with *files*."""
    root = base / name
    root.mkdir()
    if git:
        h.init_git(root, files)
    else:
        for rel, content in (files or {}).items():
            Path(root, rel).write_text(content, encoding="utf-8", newline="")
    return root


#: Committed in every workspace of the cases that need the three kinds.
THREE_KINDS = {"staged.txt": "s0\n", "unstaged.txt": "u0\n"}
OTHERS = ["staged.txt", "unstaged.txt", "untracked.txt"]


def add_three_git_changes(root: Path) -> None:
    """One staged, one unstaged and one untracked file — the user's own work,
    waiting before the run starts."""
    (root / "staged.txt").write_text("s1\n", encoding="utf-8", newline="")
    h.git(root, "add", "staged.txt")
    (root / "unstaged.txt").write_text("u1\n", encoding="utf-8", newline="")
    (root / "untracked.txt").write_text("n0\n", encoding="utf-8", newline="")


def digest(path: Path) -> str | None:
    """sha256 of the bytes on disk; None when the file is absent."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).is_file() else None


def short(value: str | None, size: int = 12) -> str:
    return value[:size] if value else "-"


def text_digest(text: str) -> str:
    """sha256 of what a text-mode write lands on this OS."""
    return hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8")).hexdigest()


def staged_digest(root: Path, name: str) -> str | None:
    """sha256 of what the index holds for *name* (``git show :name``)."""
    out = subprocess.run(["git", "-C", str(root), "show", f":{name}"], capture_output=True)
    return hashlib.sha256(out.stdout).hexdigest() if out.returncode == 0 else None


def look(root: Path, names) -> dict:
    """Worktree digests of *names* plus everything git says about the tree."""
    return {
        "files": {name: short(digest(root / name)) for name in names},
        "index": {name: short(staged_digest(root, name)) for name in OTHERS},
        "git_status": [line for line in h.git(root, "status", "--porcelain").splitlines() if line.strip()],
        "git_diff_stat": h.git(root, "diff", "--stat"),
        "git_diff_cached_stat": h.git(root, "diff", "--cached", "--stat"),
    }


# ---------------------------------------------------------------------------
# what is in the log
# ---------------------------------------------------------------------------


def brief(event: dict) -> dict:
    """One event as a reader of a timeline needs it."""
    kind, payload = event.get("kind"), event.get("payload") or {}
    info: dict = {}
    if kind in ("run_started", "run_finished"):
        info["run_id"] = payload.get("run_id")
    if kind == "run_started":
        info["resumed_from"] = payload.get("resumed_from") or ""
    if kind == "run_finished":
        info["status"] = f"{payload.get('status')}/{payload.get('finish_reason')}"
    if kind in ("tool_call", "tool_result", "tool_error", "op_started", "tool_skipped", "checkpoint_skip"):
        meta = payload.get("tool_meta") or {}
        info["tool"] = payload.get("tool_name") or payload.get("tool") or meta.get("tool_name") or ""
        if payload.get("tool_call_id") or payload.get("op_id"):
            info["op"] = payload.get("tool_call_id") or payload.get("op_id")
        for key in ("step_id", "verifiable", "code"):
            if payload.get(key):
                info[key] = payload[key]
        for key in ("targets", "effects"):
            items = payload.get(key) or meta.get(key) or []
            if items:
                info[key] = [
                    {k: (short(v) if k in ("before", "after", "content") and v else v) for k, v in e.items()}
                    if isinstance(e, dict) else e for e in items
                ]
    if kind == "run_checkpoint":
        info["last_event_seq"] = payload.get("last_event_seq")
        info["iteration"] = payload.get("iteration")
    if kind == "budget_updated":
        info["dimension"] = payload.get("dimension")
    return info


def timeline(events: list[dict]) -> list[dict]:
    return [{"seq": e.get("seq"), "kind": e["kind"], **brief(e)} for e in events]


def kinds(events: list[dict]) -> list[str]:
    return [e["kind"] for e in events]


def of_tool(events: list[dict], kind: str, tool: str = "") -> list[dict]:
    """Payloads of the events of one kind, optionally of one tool."""
    out = []
    for e in events:
        if e["kind"] != kind:
            continue
        payload = e["payload"]
        name = payload.get("tool_name") or payload.get("tool") or (payload.get("tool_meta") or {}).get("tool_name") or ""
        if not tool or name == tool:
            out.append(payload)
    return out


# ---------------------------------------------------------------------------
# crash, then what the next process does
# ---------------------------------------------------------------------------


@dataclass
class Crash:
    """One scripted turn that ended hard, and everything it left behind."""

    root: Path
    session: str
    scenario: str
    point: str
    exit_code: int
    stderr: str = ""

    @property
    def targets(self) -> list[str]:
        return SCENARIOS[self.scenario.partition("-fc")[0]]["targets"]

    def events(self) -> list[dict]:
        return h.events(self.root, self.session)

    def before(self) -> list[dict]:
        """The events as the crash left them (up to the interrupted run's
        own terminal record, which a resume writes)."""
        return [e for e in self.events() if not (
            e["kind"] == "run_finished" and e["payload"].get("finish_reason") == "interrupted")]

    def timeline(self) -> list[dict]:
        return timeline(self.events())

    @property
    def run_id(self) -> str:
        return next((e["payload"].get("run_id", "") for e in self.events() if e["kind"] == "run_started"), "")

    def digest(self, name: str) -> str | None:
        return digest(self.root / name)

    def look(self, extra: tuple[str, ...] = ()) -> dict:
        return look(self.root, self.targets + list(extra))

    def content(self, name: str) -> str:
        return (self.root / name).read_text(encoding="utf-8")

    def g_count(self) -> int:
        return self.content("log.py").count("def g(")

    def checkpoints(self) -> list[dict]:
        return of_tool(self.events(), "run_checkpoint")


def crash(base: Path, name: str, scenario: str, point: str, *, files: dict[str, str] | None = None,
          three_kinds: bool = False, checkpointer: bool = False, git: bool = True, nth: int = 1) -> Crash:
    """Start one scripted turn in a new workspace; it ends hard at the *nth*
    time *point* is reached (the first, unless told otherwise)."""
    spec = SCENARIOS[scenario.partition("-fc")[0]]
    root = workspace(base, name, {**spec["files"], **(files or {}), **(THREE_KINDS if three_kinds else {})}, git=git)
    if three_kinds:
        add_three_git_changes(root)
    return crash_in(root, scenario, point, nth=nth, checkpointer=(base / f"{name}-checkpoints.sqlite") if checkpointer else "")


def crash_in(root: Path, scenario: str, point: str, *, nth: int = 1, session: str = "", checkpointer="") -> Crash:
    """Start one scripted turn on an EXISTING workspace (its files must match
    the scenario); it ends hard at the fault point."""
    session = session or new_session()
    fault = POINTS[point] + (f":{nth}" if nth != 1 else "")
    env = dict(os.environ, AICODER_FAULT=fault, PYTHONIOENCODING="utf-8")
    env.pop("AICODER_LANGGRAPH_CHECKPOINT", None)
    proc = subprocess.run(
        [sys.executable, "-m", "aicoder.tests.w5_harness", str(root), session, scenario, fault, str(checkpointer)],
        cwd=str(REPO), capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=180,
    )
    return Crash(root=root, session=session, scenario=scenario, point=point,
                 exit_code=proc.returncode, stderr=proc.stderr[-2000:])


def fresh(root: Path, session: str, script, *, approval=EDITS_OK, io=None, answers=()):
    io = io or CountingIO(answers)
    return h.make_coder(root, list(script), approval=approval, session=session, io=io), io


def lines_of(io) -> list[str]:
    return [line for line in io.outputs + io.warnings + io.errors if line]


def about(io, *words: str) -> list[str]:
    """The IO lines that mention any of *words* (case-insensitive)."""
    return [line for line in lines_of(io) if any(w in line.lower() for w in words)]


def after_resume(crash: Crash) -> list[dict]:
    """The events logged after the interrupted attempt: its closing record,
    then everything of the attempts that continued it."""
    events = crash.events()
    first = next((i for i, e in enumerate(events) if e["kind"] == "run_finished"
                  and e["payload"].get("run_id") == crash.run_id), len(events))
    return events[first:]


def resume(root: Path, session: str, *args, script=("Done.",), answers=(), approval=EDITS_OK, io=None, rerun=()):
    """What the next process does with ``/resume-task``: a fresh coder on the
    same workspace, the plan read back from the log.  Returns ``(result,
    io)``; *io* is a :class:`CountingIO` unless one is given."""
    from aicoder.agent_runtime import AgentRuntime

    io = io or CountingIO(answers)
    coder = h.make_coder(root, list(script), approval=approval, session=session, io=io)
    with prompt_patches():  # the coder is a stub; the real one builds its prompt itself
        return AgentRuntime(coder).resume_task(*args, rerun=tuple(rerun)), io


def run_command(coder, text: str):
    """Run a slash command on a stub coder (same reason as above)."""
    with prompt_patches():
        return coder.commands.run(text)


def plain_message(root: Path, session: str, message: str = "please continue", script=("Done.",),
                  *, approval=EDITS_OK, checkpointer=None) -> tuple:
    """A new process on the same workspace and a plain message — never a
    resume command."""
    from aicoder.harness.completion import TaskSpec

    coder, io = fresh(root, session, script, approval=approval)
    if checkpointer is not None:
        from aicoder.agent_runtime import AgentRuntime

        with prompt_patches():
            result = AgentRuntime(coder, checkpointer=checkpointer).run_turn(TaskSpec(goal=message))
    else:
        result = h.run(coder, message)
    return result, io


# ---------------------------------------------------------------------------
# evidence helpers
# ---------------------------------------------------------------------------


def private_pairs() -> list[tuple[str, str]]:
    home = str(Path.home())
    pairs = [
        (sys.executable, "<python>"),
        (str(Path(getattr(sys, "_base_executable", sys.executable)).parent), "<sys-python>"),
        (str(REPO), "<repo>"),
        (home, "<home>"),
        (tempfile.gettempdir(), "<tmp>"),
        (os.environ.get("USERNAME") or os.environ.get("USER") or "", "<user>"),
        (os.environ.get("COMPUTERNAME", ""), "<host>"),
    ]
    return sorted((p for p in pairs if p[0] and len(p[0]) > 3), key=lambda p: -len(p[0]))


def mask(text: str) -> str:
    """Private paths never reach a published artifact."""
    for raw, token in private_pairs():
        for form in (raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")):
            text = text.replace(form, token)
    return text


def clean(obj):
    return json.loads(mask(json.dumps(obj, ensure_ascii=False, default=str)))


if __name__ == "__main__":
    sys.exit(child(sys.argv))
