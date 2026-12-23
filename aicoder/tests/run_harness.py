"""Runtime-level test harness (W2, extended in W3).

The real ``AgentRuntime`` / graph / tools / filesystem / verifier / git;
only the model is scripted.  ``run_harness.run`` returns the structured
:class:`RunResult` and the run's events are read back from the session's
JSONL file, exactly as a later process would see them.

W3 adds :class:`ScriptedFC` — the same scripted model through the Function
Calling runner — so both runners can be driven by the same script.
"""
from __future__ import annotations

import copy
import json
import subprocess
import time
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

from aicoder.agent_runtime import AgentRuntime
from aicoder.approval import AutoApprovalSettings, ApprovalController
from aicoder.coders.base_coder import Coder
from aicoder.coders.touched_files import TouchedFiles
from aicoder.harness.result import RunResult
from aicoder.observability.trace import load_events
from aicoder.repo import GitRepo
from aicoder.tests.conftest import MockIO, make_graph_coder, make_tool_call_xml

DEFAULT_APPROVAL = ApprovalController(AutoApprovalSettings())
NO_AUTO_CHECK = ApprovalController(AutoApprovalSettings(execute_safe_cmds=False))
#: The documented opt-in for test suites and type checks: ordinary commands
#: are MEDIUM risk and run only under this tier (or yolo).
ALL_COMMANDS = ApprovalController(AutoApprovalSettings(execute_all_cmds=True))

GOOD = "def add(a, b):\n    return a + b\n"
BROKEN = "def add(a, b):\n    return a + (\n"


def edit(path, search, replace) -> str:
    return make_tool_call_xml("edit_file", path=path, search=search, replace=replace)


def write(path, content) -> str:
    return make_tool_call_xml("write_file", path=path, content=content)


def read(path) -> str:
    return make_tool_call_xml("read_file", path=path)


def search(regex, path=".") -> str:
    """A ``search_files`` call with the parameters the real handler takes
    (the test registry knows them only after :func:`register_params`)."""
    return make_tool_call_xml("search_files", regex=regex, path=path)


def register_params(coder, name: str, params: list[str]) -> None:
    """Let the XML parser recognise every parameter a tool really has — the
    test registry only knows the first one or two (``register_params(coder,
    "search_files", ["path", "regex", "file_pattern"])``)."""
    from aicoder.tools.spec import ParamSpec, ToolSpec

    coder.tool_registry.register(ToolSpec(
        name=name, description=name,
        parameters=[ParamSpec(name=p, required=(p in ("path", "regex")), description=p, usage=p)
                    for p in params],
    ))


def writes(files: dict[str, str]) -> str:
    """One CoT response that writes every *files* entry (path -> content)."""
    return "".join(write(path, content) for path, content in files.items())


class ScriptedFC:
    """A function-calling model, scripted.

    ``responses`` is a list of ``(text, calls)``; ``calls`` is a list of
    ``(tool_name, params)``.  Tool calls are streamed the way a provider
    streams them (id + name, then argument fragments), so the runner's real
    accumulation code is exercised.  Every request's messages are kept in
    ``requests`` — what the model was shown on each call.
    """

    def __init__(self, responses: list[tuple[str, list]] | None = None):
        self.responses = list(responses or [])
        self.requests: list[list[dict]] = []
        self.calls = 0
        self.tool_calls = 0

    def __call__(self, **kwargs):
        self.calls += 1
        self.requests.append(copy.deepcopy(kwargs["messages"]))
        text, calls = self.responses.pop(0) if self.responses else ("done", [])
        self.tool_calls += len(calls)
        chunks: list = []
        if text:
            chunks.append(_delta_chunk(content=text))
        for idx, (name, params) in enumerate(calls):
            chunks.append(_delta_chunk(tool_calls=[_tool_delta(idx, tc_id=f"call{self.calls}_{idx}", name=name)]))
            arguments = json.dumps(params)
            half = len(arguments) // 2
            chunks.append(_delta_chunk(tool_calls=[_tool_delta(idx, arguments=arguments[:half])]))
            chunks.append(_delta_chunk(tool_calls=[_tool_delta(idx, arguments=arguments[half:])]))
        chunks.append(SimpleNamespace(
            choices=[], usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20,
                                              prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=0),
        ))
        return iter(chunks)

    def shown_after(self, call_index: int) -> str:
        """Everything the model was shown on request number *call_index* (0-based)."""
        return json.dumps(self.requests[call_index], ensure_ascii=False)


def _delta_chunk(content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, reasoning_content=None, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)], usage=None)


def _tool_delta(idx, tc_id=None, name=None, arguments=None):
    fn = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=idx, id=tc_id, function=fn)


def use_function_calling(coder, monkeypatch, responses) -> ScriptedFC:
    """Route *coder* through the Function Calling runner with a scripted model."""
    import litellm

    coder.main_model.capabilities.supports_tools = True
    scripted = ScriptedFC(responses)
    monkeypatch.setattr(litellm, "completion", scripted)
    return scripted


def recording_cot(coder) -> list[list[dict]]:
    """Keep every request's messages of the (already scripted) CoT model."""
    requests: list[list[dict]] = []
    original = coder.main_model.send_completion

    def send(messages, stream=False):
        requests.append(copy.deepcopy(messages))
        return original(messages, stream=stream)

    coder.main_model.send_completion = send
    return requests


def make_coder(
    root,
    responses,
    *,
    confirm=None,
    approval=DEFAULT_APPROVAL,
    mode="act",
    session="sess-test",
    auto_commits=False,
    git=False,
    io=None,
) -> "Coder":
    """A coder wired like production: approval controller, real ledger, and —
    with ``git=True`` — a real repository and the real auto-commit method."""
    coder = make_graph_coder(responses=responses, confirm_answers=confirm, mode=mode, root=str(root))
    coder.session_id = session
    coder._approval = approval
    coder.touched = TouchedFiles()
    coder.working_set = None
    coder._symbol_index = None
    coder.auto_commits = auto_commits
    if io is not None:
        coder.io = io
    if git:
        coder.repo = GitRepo(MockIO(), fnames=[str(root)])
        coder.auto_commit = MethodType(Coder.auto_commit, coder)
    else:
        coder.repo = None
    return coder


def run(coder, goal: str = "Please proceed.", **spec_kw) -> RunResult:
    """One attempt through the real runtime.  Commit messages are pinned so
    no test ever reaches the model API."""
    from aicoder.harness.completion import TaskSpec

    with patch("aicoder.coders.message_builder.build_system_messages") as s, \
         patch("aicoder.coders.message_builder.build_chat_files_messages") as c, \
         patch("aicoder.coders.message_builder.build_mode_messages") as m, \
         patch("aicoder.repo.GitRepo.get_commit_message", return_value="agent: change"):
        s.return_value = [{"role": "system", "content": "sys"}]
        c.return_value = []
        m.return_value = []
        return AgentRuntime(coder).run_turn(TaskSpec(goal=goal, **spec_kw))


def rpc_run(root, responses, goal="Please proceed.", *, approval=None, answer=None, **spec_kw):
    """One run over a real :class:`JsonRpcIO` whose stdout is captured.

    Returns ``(result, notifications)`` — what the runtime decided and what
    the TUI was told, from the same run.  ``answer(approval_id, question) ->
    bool`` decides an approval request while the run waits for it.
    """
    import io
    import json
    import threading

    from aicoder.rpc_io import JsonRpcIO

    rpc = JsonRpcIO(reader=io.StringIO(), writer=io.StringIO())
    coder = make_coder(root, responses, approval=approval or DEFAULT_APPROVAL)
    coder.io = rpc
    if answer is None:
        result = run(coder, goal, **spec_kw)
    else:
        # the approval blocks the run: answer it from this thread
        box = {}

        def turn():
            try:
                box["result"] = run(coder, goal, **spec_kw)
            except BaseException as err:  # pragma: no cover - surfaced below
                box["error"] = err

        worker = threading.Thread(target=turn, daemon=True)
        worker.start()
        question = None
        deadline = time.time() + 20
        while worker.is_alive() and time.time() < deadline:
            for line in rpc.writer.getvalue().splitlines():
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if message.get("method") == "approval/request" and message["params"]["id"] not in box:
                    question = message["params"]
                    box[question["id"]] = True
                    rpc._pending_responses[question["id"]].put(bool(answer(question["id"], question["question"])))
            time.sleep(0.01)
        worker.join(timeout=5)
        if "error" in box:
            raise box["error"]
        result = box["result"]
    notifications = [json.loads(line) for line in rpc.writer.getvalue().splitlines() if line.strip()]
    return result, notifications


def events_file(root, session="sess-test") -> Path:
    return Path(root) / ".aicoder" / "events" / f"{session or 'default'}.jsonl"


def events(root, session="sess-test") -> list[dict]:
    path = events_file(root, session)
    return load_events(str(path)) if path.exists() else []


def finished(root, session="sess-test") -> list[dict]:
    """The terminal events of a session — there is one per run, no more."""
    return [e for e in events(root, session) if e.get("kind") == "run_finished"]


def git(root, *args) -> str:
    """Raw git output (trailing newline removed).  Leading spaces matter:
    ``" M file"`` (unstaged) is not ``"M  file"`` (staged)."""
    out = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=AiCoder Test", "-c", "user.email=t@t", *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    return (out.stdout + out.stderr).rstrip("\r\n")


def init_git(root, files: dict[str, str] | None = None, *, add_gitignore=True) -> str:
    """A committed repository containing *files*; returns the HEAD sha."""
    git(root, "init", "-q")
    # The identity a developer's repository has (set globally or per
    # repository). A CI runner has none, and the product's own commit is
    # right to use the user's — so the test's repository brings its own.
    git(root, "config", "user.name", "AiCoder Test")
    git(root, "config", "user.email", "t@t")
    if add_gitignore:
        (Path(root) / ".gitignore").write_text(".aicoder/\n__pycache__/\n", encoding="utf-8")
    for name, content in (files or {}).items():
        Path(root, name).parent.mkdir(parents=True, exist_ok=True)
        Path(root, name).write_text(content, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "initial")
    return git(root, "rev-parse", "HEAD").strip()


def head(root) -> str:
    return git(root, "rev-parse", "HEAD").strip()
