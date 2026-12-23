"""W2 baseline probe — measures the behaviour that H04-H06 change.

Written against the tree *before* W2 and kept only as the record of how the
baseline was measured (the "before" column of docs/stages/W2.md).  Run from
the repo root with the W2 changes absent:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W2\\baseline_probe.py

Only the model is scripted; tools, filesystem, graph, verifier and git are
real.  Private paths are masked in the output.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import MethodType
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.getcwd())

from aicoder.agent_runtime import AgentRuntime  # noqa: E402
from aicoder.approval import AutoApprovalSettings, ApprovalController  # noqa: E402
from aicoder.coders.base_coder import Coder  # noqa: E402
from aicoder.coders.touched_files import TouchedFiles  # noqa: E402
from aicoder.graph import state as graph_state  # noqa: E402
from aicoder.observability.trace import load_events  # noqa: E402
from aicoder.repo import GitRepo  # noqa: E402
from aicoder.runners import _runner_registry  # noqa: E402
from aicoder.tests.conftest import MockIO, make_graph_coder, make_tool_call_xml  # noqa: E402

GOOD = "def add(a, b):\n    return a + b\n"
BROKEN = "def add(a, b):\n    return a + (\n"


def mask(text: str, tmp: str) -> str:
    for raw, token in [
        (sys.executable, "<python>"),
        (str(Path.home()), "<home>"),
        (os.getcwd(), "<repo>"),
    ]:
        text = text.replace(raw, token).replace(raw.replace("\\", "/"), token)
    return text.replace(tmp, "<tmp>")


def edit(path, search, replace):
    return make_tool_call_xml("edit_file", path=path, search=search, replace=replace)


def turn(root, responses, *, session=None, confirm=None, approval=None,
         auto_commits=False, git=False, model=None, inputs=None):
    """``responses`` scripts the model, ``inputs`` lists the user turns."""
    coder = make_graph_coder(responses=responses, confirm_answers=confirm, root=str(root))
    responses_user_inputs = inputs or ["Please proceed."]
    coder.session_id = session
    coder._approval = approval or ApprovalController(AutoApprovalSettings())
    coder.touched = TouchedFiles()
    coder.working_set = None
    coder._symbol_index = None
    coder.auto_commits = auto_commits
    if model is not None:
        coder.main_model = model
        coder.stream = False
    if git:
        coder.repo = GitRepo(MockIO(), fnames=[str(root)])
        coder.auto_commit = MethodType(Coder.auto_commit, coder)
    else:
        coder.repo = None

    runtime = AgentRuntime(coder)
    seen = {"coder_keys": None, "runner_keys": None, "state": None}
    real_invoke = runtime.graph.invoke

    def spy(state, *a, **kw):
        seen["coder_keys"] = sorted(graph_state._coder_registry)
        seen["runner_keys"] = sorted(_runner_registry)
        out = real_invoke(state, *a, **kw)
        seen["state"] = {k: out.get(k) for k in ("phase", "loop_count", "final_response")}
        return out

    runtime.graph.invoke = spy
    texts = []
    with patch("aicoder.coders.message_builder.build_system_messages") as s, \
         patch("aicoder.coders.message_builder.build_chat_files_messages") as c, \
         patch("aicoder.coders.message_builder.build_mode_messages") as m:
        s.return_value = [{"role": "system", "content": "sys"}]
        c.return_value = []
        m.return_value = []
        for user_input in responses_user_inputs:
            try:
                texts.append(runtime.run_user_turn(user_input))
            except Exception as exc:  # the probe reports, it does not fail
                texts.append(f"<raised {type(exc).__name__}: {exc}>")
    events = load_events(os.path.join(str(root), ".aicoder", "events", f"{session or 'default'}.jsonl"))
    kinds = []
    for e in events:  # load_events returns plain dicts
        k = e.get("kind", "")
        if k == "verification_result":
            p = e.get("payload", {})
            k = f"{k}:{p.get('task_id')}:{p.get('status')}"
        kinds.append(k)
    return {"text": texts, "phase": seen["state"], "event_kinds": kinds,
            "coder_registry_keys_during_run": seen["coder_keys"],
            "runner_registry_keys_during_run": seen["runner_keys"],
            "ledger": sorted(coder.touched.all()), "coder": coder}


def git_state(root):
    def g(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, encoding="utf-8").stdout.strip()
    return {"log": g("log", "--oneline"), "status": g("status", "--short")}


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="w2 baseline ")
    out = {}

    # --- samples: one success, one failure, one without a check -------------
    def sample(name, responses, approval=None):
        root = Path(tmp) / name.replace(" ", "-")
        root.mkdir()
        (root / "calc.py").write_text(GOOD, encoding="utf-8")
        r = turn(root, responses, confirm=[True] * 4, approval=approval)
        out[name] = {k: r[k] for k in ("text", "phase", "event_kinds", "ledger")}

    sample("sample success", ["Fixing.\n" + edit("calc.py", "return a + b", "return a + b + 0"), "Done."])
    sample("sample failure", ["Breaking.\n" + edit("calc.py", "return a + b", "return a + ("), "Done."])
    sample("sample no check", ["Fixing.\n" + edit("calc.py", "return a + b", "return a + b + 0"), "Done."],
           approval=ApprovalController(AutoApprovalSettings(execute_safe_cmds=False)))

    # --- defect: the ledger of turn 1 leaks into turn 2 ---------------------
    root = Path(tmp) / "ledger-inheritance"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "b.py").write_text("y = 1\n", encoding="utf-8")
    responses = ["One.\n" + edit("a.py", "x = 1", "x = 2"), "Done.",
                 "Two.\n" + edit("b.py", "y = 1", "y = 2"), "Done."]
    r = turn(root, responses, confirm=[True] * 4, session="sess-A",
             inputs=["edit a.py", "edit b.py"])
    out["ledger after two turns of one session"] = r["ledger"]

    # --- auto-commit: fires whenever the run ends right after an edit round
    # (here: the loop budget runs out), without looking at the checks -------
    def commit_case(name, rounds):
        root = Path(tmp) / name.replace(" ", "-")
        root.mkdir()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        g = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        (root / "calc.py").write_text(GOOD, encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "calc.py"], check=True)
        subprocess.run([*g, "commit", "-q", "-m", "add calc.py"], check=True)
        before = git_state(root)
        r = turn(root, rounds, confirm=[True] * len(rounds), auto_commits=True, git=True)
        return {
            "phase": r["phase"],
            "last_checks": [k for k in r["event_kinds"] if k.startswith("verification_result")][-2:],
            "git_before": before, "git_after": git_state(root),
            "committed_file_is_broken": "return a + (" in (root / "calc.py").read_text(encoding="utf-8"),
        }

    break_it = "Breaking.\n" + edit("calc.py", "return a + b", "return a + (")
    fix_it = "Fixing.\n" + edit("calc.py", "return a + (", "return a + b")
    out["auto-commit after a normal finish (check failed)"] = commit_case(
        "commit normal finish", [break_it, "Done."],
    )
    out["auto-commit after the loop budget runs out (last check failed)"] = commit_case(
        "commit budget cut", [break_it, fix_it, break_it, fix_it, break_it],
    )

    # --- defect: two sessions without an id share the registry key ---------
    keys = []
    for i in range(2):
        root = Path(tmp) / f"default-{i}"
        root.mkdir()
        r = turn(root, ["Just a text answer."], session=None)
        keys.append({"coder_keys": r["coder_registry_keys_during_run"],
                     "runner_keys": r["runner_registry_keys_during_run"]})
    out["registry keys of two id-less sessions"] = keys

    # --- defect: an LLM error leaves no terminal record ---------------------
    root = Path(tmp) / "llm-error"
    root.mkdir()
    model = MagicMock()
    model.name = "bad-model"
    model.capabilities = MagicMock(supports_tools=True)
    model.send_completion = MagicMock(side_effect=RuntimeError("API down"))
    r = turn(root, [], session="sess-err", model=model)
    out["llm error"] = {"text": r["text"], "phase": r["phase"], "event_kinds": r["event_kinds"]}

    # --- defect: "Done" with no change is indistinguishable from success ----
    root = Path(tmp) / "says-done"
    root.mkdir()
    (root / "calc.py").write_text(GOOD, encoding="utf-8")
    r = turn(root, ["Done."], confirm=[])
    out["model says done without any change"] = {
        "text": r["text"], "phase": r["phase"], "ledger": r["ledger"], "event_kinds": r["event_kinds"],
    }

    print(mask(json.dumps(out, ensure_ascii=False, indent=2), tmp))


if __name__ == "__main__":
    main()
