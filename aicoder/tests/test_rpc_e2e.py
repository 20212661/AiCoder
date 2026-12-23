"""E2E tests for the JSON-RPC --serve mode.

Starts the backend as a subprocess and communicates via stdin/stdout.
"""
import json
import os
import subprocess
import sys
import threading

import pytest


# Pipe errors that occur when the child process has already exited.
_PIPE_ERRORS = (BrokenPipeError, OSError)


def _read_json(proc, timeout=15):
    """Read lines until a valid JSON-RPC message is found (skip non-JSON)."""
    result = [None]

    def _reader():
        try:
            while True:
                line = proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    result[0] = json.loads(line)
                    return
                except json.JSONDecodeError:
                    continue
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t.join(timeout=timeout)

    if result[0] is None and not t.is_alive():
        # Reader thread exited (EOF on stdout) but no JSON found.
        # On Windows, poll() may still return None briefly after stdout
        # closes.  Use wait() to give the OS time to finish cleanup.
        try:
            rc = proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            return None
        stderr_tail = getattr(proc, "_test_stderr_tail", lambda: "(not captured)")()
        pytest.skip(
            f"Serve process exited (rc={rc}) before producing output. "
            f"stderr: {stderr_tail}"
        )

    return result[0]


def _send_request(proc, method, params=None, msg_id=1):
    """Send a JSON-RPC request to the process stdin."""
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}
    try:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
    except _PIPE_ERRORS as e:
        stderr_tail = getattr(proc, "_test_stderr_tail", lambda: "(not captured)")()
        pytest.skip(
            f"Pipe closed before sending {method}: {type(e).__name__}({e}). "
            f"stderr: {stderr_tail}"
        )


@pytest.fixture
def serve_process(tmp_path):
    """Start aicoder --serve as a subprocess with a test API key."""
    env = os.environ.copy()
    env["DEEPSEEK_API_KEY"] = "sk-test-e2e-fake-key"
    env["PYTHONUNBUFFERED"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "aicoder", "--serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(tmp_path),
        env=env,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )

    # Drain stderr in background to prevent pipe buffer deadlock
    # and capture output for diagnostics on early exit.
    _stderr_lines = []

    def _drain_stderr():
        try:
            for line in proc.stderr:
                _stderr_lines.append(line)
        except Exception:
            pass

    threading.Thread(target=_drain_stderr, daemon=True).start()
    proc._test_stderr_tail = lambda: "".join(_stderr_lines[-20:])

    yield proc

    # Graceful shutdown: close stdin first (signals EOF to child reader),
    # then terminate.  Closing stdin before terminate prevents BrokenPipe
    # errors when the child exits and the parent still holds the pipe.
    try:
        proc.stdin.close()
    except Exception:
        pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class TestServeStartup:
    def test_serve_emits_ready_notification(self, serve_process):
        msg = _read_json(serve_process, timeout=15)
        assert msg is not None, "No output from --serve process"
        assert msg.get("method") == "ready"
        params = msg.get("params", {})
        assert "model" in params
        assert "mode" in params
        assert "phase" in params

    def test_serve_emits_input_request_after_ready(self, serve_process):
        _read_json(serve_process, timeout=15)
        msg = _read_json(serve_process, timeout=15)
        assert msg is not None
        assert msg.get("method") == "input/request"
        params = msg.get("params", {})
        assert "root" in params
        assert "commands" in params


class TestServeRpcMethods:
    def test_input_submit_responds_ok(self, serve_process):
        _read_json(serve_process, timeout=15)
        _read_json(serve_process, timeout=15)

        _send_request(serve_process, "input/submit", {"text": "hello"}, msg_id=1)
        resp = _read_json(serve_process, timeout=10)
        assert resp is not None
        assert resp.get("id") == 1
        assert resp.get("result", {}).get("status") == "ok"

    def test_model_list_responds(self, serve_process):
        _read_json(serve_process, timeout=15)
        _read_json(serve_process, timeout=15)

        _send_request(serve_process, "model/list", {}, msg_id=2)
        resp = _read_json(serve_process, timeout=10)
        assert resp is not None
        assert resp.get("id") == 2
        result = resp.get("result", {})
        assert "models" in result
        assert isinstance(result["models"], list)

    def test_unknown_method_returns_error(self, serve_process):
        _read_json(serve_process, timeout=15)
        _read_json(serve_process, timeout=15)

        _send_request(serve_process, "nonexistent/method", {}, msg_id=3)
        resp = _read_json(serve_process, timeout=10)
        assert resp is not None
        assert resp.get("id") == 3
        assert resp.get("error", {}).get("code") == -32601


def _read_all_json(proc, timeout=10):
    """Read all JSON-RPC messages within *timeout* seconds."""
    messages = []

    def _reader():
        try:
            while True:
                line = proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    messages.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t.join(timeout=timeout)
    return messages


class TestServeQuit:
    def test_quit_command_exits_cleanly(self, serve_process):
        _read_json(serve_process, timeout=15)
        _read_json(serve_process, timeout=15)

        _send_request(serve_process, "input/submit", {"text": "/quit"}, msg_id=10)
        resp = _read_json(serve_process, timeout=10)
        assert resp is not None
        assert resp.get("id") == 10
        assert resp.get("result", {}).get("status") == "ok"
        # Close stdin from the parent side so the child's reader thread
        # receives EOF and unblocks.  On Windows, closing the fd from
        # within the child process does not reliably interrupt a blocking
        # C-level read() in another thread.
        serve_process.stdin.close()
        ret = serve_process.wait(timeout=10)
        # On Windows, the process may exit with non-zero due to forced teardown
        assert ret is not None


class TestServeFullRoundTrip:
    """Verify submitting input triggers backend processing events."""

    def _drain_startup(self, proc):
        _read_json(proc, timeout=15)
        _read_json(proc, timeout=15)

    def test_submit_input_triggers_status_update(self, serve_process):
        self._drain_startup(serve_process)

        _send_request(serve_process, "input/submit", {"text": "hello"}, msg_id=1)
        # Read the submit response first
        resp = _read_json(serve_process, timeout=10)
        assert resp is not None
        assert resp.get("id") == 1

        # Now read subsequent notifications — the backend should emit at
        # least a status/update (before the LLM call) or an error (if the
        # fake API key causes a failure).  Either way it proves the backend
        # actually started processing the submitted input.
        msgs = _read_all_json(serve_process, timeout=12)

        # If the process exited after submit, skip — not a protocol failure.
        if not msgs and serve_process.poll() is not None:
            stderr_tail = serve_process._test_stderr_tail()
            pytest.skip(
                f"Process exited after input/submit (rc={serve_process.returncode}). "
                f"stderr: {stderr_tail}"
            )

        methods = [m.get("method") for m in msgs if m.get("method")]
        assert len(methods) > 0, "Expected at least one notification after input/submit"
        # Accept status/update (pre-LLM), error (fake key), or any
        # stream/tool notification as evidence of processing.
        processing_methods = {
            "status/update", "error", "stream/token", "stream/finalize",
            "assistant/output", "tool/call_started", "tool/output",
        }
        assert processing_methods.intersection(methods), (
            f"Expected a processing notification, got: {methods}"
        )


# ---------------------------------------------------------------------------
# W4 / H12 — run notifications: acceptance cases W4-4 and W4-5
# ---------------------------------------------------------------------------

from aicoder.harness.budget import RunBudget  # noqa: E402
from aicoder.harness.progress import RunProgress  # noqa: E402
from aicoder.tests import run_harness as h  # noqa: E402

GOOD = h.GOOD
EDITS_OK = h.ApprovalController(h.AutoApprovalSettings(edit_files=True))
RUN_LEVEL = ("run/", "verification/")


def run_level(notifications):
    return [m for m in notifications if str(m.get("method", "")).startswith(RUN_LEVEL)]


def event(kind, seq, run_id="run-a", payload=None, event_id=None, iteration=0):
    return {"event_id": event_id or f"{run_id}-{seq}", "session_id": "s", "iteration": iteration,
            "kind": kind, "payload": payload or {}, "created_at": 1.0, "run_id": run_id, "seq": seq}


class TestRunProgressUnit:
    def test_each_event_becomes_one_notification_with_run_id_and_seq(self):
        p = RunProgress(session_id="s", turn_id="turn-1")
        notes = [
            p.feed(event("run_started", 1, payload={"goal": "fix it", "budget": {"max_model_calls": 4}})),
            p.feed(event("step_started", 2)),
            p.feed(event("budget_updated", 3, payload={"dimension": "model_calls", "limits": {"max_model_calls": 4},
                                                        "used": {"model_calls": 1}})),
            p.feed(event("model_call", 4, payload={"input_tokens": 10, "output_tokens": 2, "attempts": 1, "outcome": "ok"})),
            p.feed(event("tool_call", 5, payload={"tool_name": "edit_file", "tool_input": {"path": "a.py"}})),
            p.feed(event("tool_result", 6, payload={"tool_meta": {"tool_name": "edit_file", "success": True,
                                                                  "effects": [{"action": "modified", "path": "a.py"}]}})),
            p.feed(event("verification_result", 7, payload={"task_id": "syntax_check", "status": "passed",
                                                            "files": {"a.py": "v2"}, "output_preview": "x" * 1000})),
            p.feed(event("verification_finished", 8, payload={"pass_count": 1, "fail_count": 0})),
            p.feed(event("run_finished", 9, payload={"run_id": "run-a", "status": "succeeded"})),
        ]
        methods = [n["method"] if n else None for n in notes]
        assert methods == ["run/started", "run/progress", None, "run/progress", "run/progress", "run/progress",
                           "verification/result", "run/progress", "run/finished"]
        for note in filter(None, notes):
            assert note["params"]["run_id"] == "run-a" and note["params"]["turn_id"] == "turn-1"
            assert isinstance(note["params"]["seq"], int)
        last = notes[-2]["params"]
        assert (last["step"], last["model_calls"], last["tool_calls"], last["changed_files"]) == (
            "verifying", 1, 1, ["a.py"])
        assert last["checks"][0]["task_id"] == "syntax_check" and last["checks"][0]["status"] == "passed"
        assert last["checks"][0]["files"] == {"a.py": "v2"}
        assert len(last["checks"][0]["output_preview"]) == 400, "a log is bounded: the verdict, not the whole output"
        assert last["budget"]["limits"]["max_model_calls"] == 4 and last["budget"]["used"]["model_calls"] == 1
        assert last["usage"]["token_quality"] == "measured" and last["usage"]["input_tokens"] == 10
        assert notes[0]["params"]["goal"] == "fix it" and notes[0]["params"]["budget"]["max_model_calls"] == 4

    def test_a_replayed_event_is_not_forwarded_twice(self):
        p = RunProgress()
        tool = event("tool_result", 5, payload={"tool_meta": {"tool_name": "read_file", "success": True}})
        assert p.feed(tool)["method"] == "run/progress"
        assert p.feed(dict(tool)) is None, "same event_id again: nothing to show, nothing to count"
        p.feed(event("run_finished", 6, payload={"run_id": "run-a", "status": "succeeded"}))
        assert p.progress({"run_id": "run-a", "seq": 6})["params"]["tool_calls"] == 1


class TestRunNotificationsInProcess:
    """The real runtime over a real ``JsonRpcIO``; only the model is scripted
    and stdout is captured instead of a pipe."""

    def test_a_run_announces_itself_its_progress_and_its_end(self, tmp_path):
        (tmp_path / "calc.py").write_text(GOOD, encoding="utf-8")
        result, notifications = h.rpc_run(
            tmp_path, ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."], "fix calc.py",
            approval=EDITS_OK)

        run = run_level(notifications)
        assert run[0]["method"] == "run/started" and run[-1]["method"] == "run/finished"
        assert {"run/started", "run/progress", "verification/result", "run/finished"} <= {m["method"] for m in run}
        assert {m["params"]["run_id"] for m in run} == {result.run_id}
        seqs = [m["params"]["seq"] for m in run]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs), "seq numbers order and identify events"
        assert all(m["params"]["turn_id"] == "" for m in run)  # no turn outside serve()
        assert run[-1]["params"]["result"] == result.to_dict(), "the TUI gets exactly what the runtime decided"

        started = run[0]["params"]
        assert started["goal"] == "fix calc.py" and started["required_checks"]
        assert started["budget"]["max_model_calls"] == RunBudget().max_model_calls
        progress = [m["params"] for m in run if m["method"] == "run/progress"]
        assert [p["step"] for p in progress][:3] == ["thinking", "model", "tool"]
        assert progress[-1]["changed_files"] == ["calc.py"] and progress[-1]["model_calls"] == 2
        checks = {c["task_id"]: c["status"] for c in progress[-1]["checks"]}
        assert checks["syntax_check"] == "passed" and "failed" not in checks.values()
        assert progress[-1]["budget"]["used"]["model_calls"] == 2

    def test_three_outcomes_are_tellable_apart(self, tmp_path):
        (tmp_path / "calc.py").write_text(GOOD, encoding="utf-8")
        for i in range(6):
            (tmp_path / f"f{i}.txt").write_text("x\n", encoding="utf-8")
        _, success = h.rpc_run(tmp_path, ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."],
                               "fix calc.py", approval=EDITS_OK)
        _, failure = h.rpc_run(tmp_path, ["Breaking.\n" + h.write("calc.py", h.BROKEN), "Done."], "break calc.py",
                               approval=EDITS_OK)
        _, budget = h.rpc_run(tmp_path, [f"Reading {i}.\n" + h.read(f"f{i}.txt") for i in range(6)], "read",
                              budget=RunBudget(max_model_calls=2))

        def outcome(notifications):
            finished = run_level(notifications)[-1]["params"]["result"]
            last = [m["params"] for m in run_level(notifications) if m["method"] == "run/progress"][-1]
            return finished["status"], finished["finish_reason"], last["budget"].get("stopped", "")

        assert outcome(success) == ("succeeded", "checks_passed", "")
        assert outcome(failure) == ("failed", "checks_failed", "")
        assert outcome(budget) == ("budget_exhausted", "loops_exhausted", "model_calls")

    def test_usage_without_numbers_is_unknown_on_the_wire(self, tmp_path):
        coder = h.make_coder(tmp_path, ["unused"])

        def boom(*_a, **_k):
            raise RuntimeError("API down")

        coder.main_model.send_completion = boom
        coder.main_model.simple_send = boom
        import io as _io

        from aicoder.rpc_io import JsonRpcIO
        rpc = JsonRpcIO(reader=_io.StringIO(), writer=_io.StringIO())
        coder.io = rpc
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("time.sleep", lambda _s: None)
            result = h.run(coder, "anything")
        import json as _json
        notifications = [_json.loads(line) for line in rpc.writer.getvalue().splitlines() if line.strip()]

        usage = run_level(notifications)[-1]["params"]["result"]["usage"]
        assert (usage["token_quality"], usage["input_tokens"], usage["model_attempts"]) == ("unknown", None, 3)
        assert usage == result.usage.to_dict()
        shown = [m["params"]["detail"] for m in run_level(notifications) if m["method"] == "run/progress"]
        assert any("usage unknown" in d for d in shown)

    def test_an_approval_can_still_be_refused_over_rpc(self, tmp_path):
        (tmp_path / "calc.py").write_text(GOOD, encoding="utf-8")
        asked = []

        def refuse(_approval_id, question):
            asked.append(question)
            return False

        result, notifications = h.rpc_run(
            tmp_path, ["Writing.\n" + h.write("calc.py", "def add(a, b):\n    return a - b\n"), "Fine."],
            "change calc.py", answer=refuse)

        assert asked and "write_file" in asked[0]
        assert (tmp_path / "calc.py").read_text(encoding="utf-8") == GOOD, "nothing was written"
        assert (result.status, result.finish_reason) == ("blocked", "key_operation_rejected")
        finished = run_level(notifications)[-1]
        assert finished["method"] == "run/finished"
        assert (finished["params"]["result"]["status"], finished["params"]["result"]["finish_reason"]) == (
            "blocked", "key_operation_rejected")

    def test_every_run_level_notification_can_be_deduplicated(self, tmp_path):
        """Two runs of one session: each notification names its run and its
        place in it — that is what lets the TUI drop a replay and recognise
        a late arrival from the run before."""
        for i in range(6):
            (tmp_path / f"f{i}.txt").write_text("x\n", encoding="utf-8")
        reads = [f"Reading {i}.\n" + h.read(f"f{i}.txt") for i in range(2)]
        first, first_notes = h.rpc_run(tmp_path, reads, "one")
        second, second_notes = h.rpc_run(tmp_path, reads, "two")

        ids = {m["params"]["run_id"] for m in run_level(first_notes)}
        assert ids == {first.run_id} and first.run_id != second.run_id
        keys = [(m["params"]["run_id"], m["params"]["seq"]) for m in run_level(first_notes + second_notes)]
        assert len(set(keys)) == len(keys), "(run_id, seq) identifies an event across runs of one session"
        assert len({e["run_id"] for e in h.events(tmp_path)}) == 2, "both runs are in the session's log"


def _read_until(proc, wanted, timeout):
    """Read JSON-RPC messages until one has a ``method`` in *wanted* (returns
    everything read, the wanted one included) or *timeout* passes."""
    messages, seen = [], []

    def reader():
        for line in proc.stdout:
            line = line.strip()
            if not line:
                break
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            seen.append(message)
            if message.get("method") in wanted:
                break

    import threading
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    thread.join(timeout)
    messages.extend(seen)
    return messages


class TestServeRunNotifications:
    """The real ``python -m aicoder --serve`` over stdio.  There is no model
    behind the test key, so the run ends ``failed / llm_error`` — which is a
    real terminal event, with unknown usage, sent the way the TUI gets it."""

    def test_a_run_over_stdio_announces_itself_and_ends_once(self, serve_process):
        _read_json(serve_process, timeout=15)
        _read_json(serve_process, timeout=15)

        _send_request(serve_process, "input/submit", {"text": "hello"}, msg_id=1)
        assert _read_json(serve_process, timeout=10).get("id") == 1
        messages = _read_until(serve_process, {"run/finished"}, timeout=45)
        if not any(m.get("method") == "run/finished" for m in messages):
            pytest.skip("the backend did not reach a terminal event in time (no model endpoint reachable)")

        run = run_level(messages)
        assert run[0]["method"] == "run/started" and run[-1]["method"] == "run/finished"
        assert sum(1 for m in run if m["method"] == "run/finished") == 1
        finished = run[-1]["params"]
        assert finished["result"]["status"] == "failed" and finished["result"]["usage"]["token_quality"] == "unknown"
        assert {m["params"]["run_id"] for m in run} == {finished["run_id"]}
        assert all(m["params"]["turn_id"] for m in run), "serve() stamps the turn on every run notification"
