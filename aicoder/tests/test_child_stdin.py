"""A child process must never inherit the backend's own stdin.

Found in the TUI on 2026-12-22, the first day a real model was used through
it.  In ``--serve`` mode the backend's stdin is the pipe the TUI writes
JSON-RPC requests to, and a reader thread sits in a blocking read on it.  On
Windows a child that inherits that handle hangs — ``git rev-parse``,
``python -c``, anything — until the caller's timeout: the workspace baseline
ran into its 60 s timeout and was then recorded as "not a git repository",
so W5's record of the user's uncommitted work never existed in the TUI, and
a check ran into its own timeout.  Nothing showed it before because every
test and every demo starts ``aicoder exec`` as a child whose stdin is not
such a pipe.

Every process the backend starts therefore gets a stdin of its own.  Each
case here runs one of those calls inside a child made to look like the serve
backend, and expects it back quickly and with a real answer.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: What runs inside the child.  ``what`` picks the call, ``root`` is the workspace.
CHILD = textwrap.dedent(
    """
    import json, os, sys, threading, time
    read_end, keep = os.pipe()
    os.dup2(read_end, 0)                                     # our stdin: a pipe nobody writes to ...
    threading.Thread(target=lambda: os.read(0, 1), daemon=True).start()   # ... with a read pending on it
    started = time.monotonic()
    what, root = sys.argv[1], sys.argv[2]
    if what == "baseline":
        from aicoder.workspace.baseline import _git
        ok = bool(_git(root, "rev-parse", "--show-toplevel"))
    elif what == "recovery":
        from aicoder.recovery.tasks import _git
        ok = bool(_git(root, "rev-parse", "--show-toplevel"))
    elif what == "check":
        from aicoder.verification.runner import run_verification_tasks
        from aicoder.verification.types import VerificationTask
        task = VerificationTask(task_id="t", name="t", argv=[sys.executable, "-c", "print('ok')"], cwd=root,
                                 level="light")
        ok = run_verification_tasks([task], root=root).results[0].status == "passed"
    elif what == "shell":
        from aicoder.tools.shell_session import _spawn
        ok = "hi" in (_spawn("echo hi", 10, root).stdout or "").lower()
    else:
        raise SystemExit("unknown case " + what)
    print("RESULT " + json.dumps({"ok": ok, "seconds": round(time.monotonic() - started, 2)}))
    """
)

CASES = ["baseline", "recovery", "check", "shell"]


def in_a_serve_like_child(what: str) -> dict:
    """One call, inside a child whose stdin is an open pipe with a read
    pending — the serve backend's situation.  The parent's own stdin is
    never involved: the child builds its own."""
    proc = subprocess.run(
        [sys.executable, "-c", CHILD, what, str(REPO)], cwd=str(REPO), stdin=subprocess.DEVNULL,
        capture_output=True, encoding="utf-8", errors="replace", timeout=25,
    )
    lines = [line for line in proc.stdout.splitlines() if line.startswith("RESULT ")]
    assert lines, f"the child did not get to the end (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr[-800:]}"
    return json.loads(lines[-1][len("RESULT "):])


@pytest.mark.parametrize("what", CASES)
def test_a_child_of_the_serve_backend_does_not_hang_on_its_stdin(what):
    started = time.monotonic()
    result = in_a_serve_like_child(what)
    assert result["ok"], f"{what} came back without an answer: {result}"
    assert result["seconds"] < 10, f"{what} took {result['seconds']} s: it waited on the inherited stdin"
    assert time.monotonic() - started < 20
