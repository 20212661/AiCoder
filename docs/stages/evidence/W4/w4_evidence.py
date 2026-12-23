"""W4 evidence generator — the acceptance cases W4-1 … W4-5 (docs/stages/W4.md).

Regenerates everything under ``cases/``, ``samples/``, ``demo/`` and the TUI
fixtures under ``aicoder-tui/tests/fixtures/`` from real runs: the real
runtime, tools, filesystem, graph, verifier, event store and RPC IO, with
only the model scripted.  Run from the repo root with the dev venv after
``npm --prefix aicoder-tui ci``:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W4\\w4_evidence.py

The three scripts of the roadmap's acceptance ("运行同一任务的成功、测试
失败、预算用完三种脚本") are run three times each — as the CLI shows them, as
the backend tells the TUI over JSON-RPC, and through the TUI's real run store
(``aicoder-tui/scripts/replay-run.ts``) — so the three can be compared on one
run's result.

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
from unittest.mock import patch

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W4 -> repo root
TUI = REPO / "aicoder-tui"
FIXTURES = TUI / "tests" / "fixtures"
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from aicoder.harness import budget as budget_module  # noqa: E402
from aicoder.harness.budget import FakeClock, RunBudget  # noqa: E402
from aicoder.harness.progress import RunProgress  # noqa: E402
from aicoder.harness.result import Usage  # noqa: E402
from aicoder.history import ChatSummary  # noqa: E402
from aicoder.tests import run_harness as h  # noqa: E402
from aicoder.tests.conftest import make_graph_coder  # noqa: E402

GOAL_LONG = "summarise the big files"
WINDOW, RESERVE = 12000, 4096
EDITS_OK = h.ApprovalController(h.AutoApprovalSettings(edit_files=True))
NEEDLE = "needle"


# ---------------------------------------------------------------------------
# masking / saving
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


def save(relative: str, content) -> None:
    path = HERE / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
    text = mask(content)
    leaks = [raw for raw, _ in private_pairs() if raw in text]
    assert not leaks, f"evidence would leak private paths: {leaks!r}"
    path.write_text(text, encoding="utf-8", newline="\n")


def outcome(result) -> dict:
    """The part of a RunResult a reader of the record needs."""
    usage = result.usage
    return clean({
        "status": result.status,
        "finish_reason": result.finish_reason,
        "reason": result.reason,
        "changed_files": result.changed_files,
        "unmet": result.unmet,
        "model_calls": usage.model_calls,
        "tool_calls": usage.tool_calls,
        "usage": usage.to_dict(),
        "budget": result.budget and {
            "limits": result.budget["limits"], "used": result.budget["used"],
            "stopped": result.budget["stopped"], "stall": result.budget["stall"],
        },
    })


# ---------------------------------------------------------------------------
# scenarios and views
# ---------------------------------------------------------------------------


def reads(n: int) -> list[str]:
    return [f"Reading {i}.\n" + h.read(f"f{i}.txt") for i in range(n)]


def workspace(base: Path, name: str, files: dict[str, str] | None = None, reads_n: int = 0) -> Path:
    root = base / name
    root.mkdir()
    for rel, content in (files or {}).items():
        (root / rel).write_text(content, encoding="utf-8")
    for i in range(reads_n):
        (root / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    return root


def events_of(root: Path, kind: str) -> list[dict]:
    return [e["payload"] for e in h.events(root) if e["kind"] == kind]


def terminal_events(root: Path) -> list[dict]:
    return [e["payload"] for e in h.finished(root)]


BROKEN = "def add(a, b):\n    return a + (\n"

#: The three scripts of the roadmap's W4 acceptance.  Each gets a fresh
#: workspace; ``confirm`` answers the write approval the way a user would.
SCENARIOS = {
    "success": {
        "goal": "fix calc.py",
        "files": {"calc.py": h.GOOD}, "confirm": [True],
        "responses": ["Fixing.\n" + h.edit("calc.py", "return a + b", "return a + b + 0"), "Done."],
    },
    "failed": {
        "goal": "break calc.py",
        "files": {"calc.py": h.GOOD}, "confirm": [True],
        "responses": ["Breaking.\n" + h.write("calc.py", BROKEN), "Done."],
    },
    "budget": {
        "goal": "read every file",
        "files": {}, "reads": 6, "confirm": [],
        "responses": reads(6), "budget": RunBudget(max_model_calls=2),
    },
}
SCENARIO_ORDER = ("success", "failed", "budget")


class TranscriptIO:
    """What the CLI prints, in order: assistant text, tool output, warnings,
    the run line and the usage line (the same calls ``InputOutput`` gets)."""

    def __init__(self, confirm=None):
        self.lines: list[tuple[str, str]] = []
        self._confirm = list(confirm or [])
        self.cancel_requested = False

    def tool_output(self, message="", **_kw):
        self.lines.append(("output", message))

    def tool_error(self, message=""):
        self.lines.append(("error", message))

    def tool_warning(self, message=""):
        self.lines.append(("warning", message))

    def user_input(self, message, log_only=True):
        self.lines.append(("user", message))

    def print_streaming(self, token):
        pass  # re-assembled at finalize

    def print_assistant_output(self, text):
        self.lines.append(("assistant", text))

    def finalize_streaming(self, text, is_intermediate=False):
        self.lines.append(("assistant", text))

    def confirm_ask(self, question, **_kw):
        return self._confirm.pop(0) if self._confirm else False

    def request_structured_approval(self, kind, desc, preview):
        self.lines.append(("approval", desc.split("\n", 1)[0]))
        return self._confirm.pop(0) if self._confirm else False

    def read_text(self, filename):
        # the file tools read and write through the IO, as InputOutput does
        try:
            with open(filename, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            return None

    def write_text(self, filename, content):
        with open(filename, "w", encoding="utf-8") as f:
            f.write(content)


def cli_view(result, transcript: TranscriptIO) -> dict:
    run_lines = [text for kind, text in transcript.lines if text.startswith("[run]")]
    usage_lines = [text for kind, text in transcript.lines if text.startswith("usage:")]
    changed = re.search(r"(\d+) file\(s\) changed", run_lines[-1]) if run_lines else None
    return clean({
        "run_line": run_lines[-1] if run_lines else "",
        "usage_line": usage_lines[-1] if usage_lines else "",
        "status": run_lines[-1].split()[1] if run_lines else "",
        "changed_count": int(changed.group(1)) if changed else 0,
        "final_response": result.final_response,
        "transcript": [text for kind, text in transcript.lines if text],
    })


def rpc_view(notifications: list[dict]) -> dict:
    run = [m for m in notifications if str(m.get("method", "")).startswith(("run/", "verification/"))]
    finished = run[-1]["params"]["result"]
    seqs = [m["params"]["seq"] for m in run]
    return clean({
        "notifications": len(run),
        "methods": [m["method"] for m in run],
        "seq_strictly_increasing": seqs == sorted(seqs) and len(set(seqs)) == len(seqs),
        "status": finished["status"],
        "finish_reason": finished["finish_reason"],
        "changed_files": sorted(finished["changed_files"]),
        "usage": finished["usage"],
        "budget_stopped": (finished.get("budget") or {}).get("stopped", ""),
    })


def replay(path: Path, *flags: str) -> tuple[dict, list[str]]:
    """The TUI's run store on a notification file: ``(final state, panel lines)``."""
    node = shutil.which("node")
    cli = TUI / "node_modules" / "tsx" / "dist" / "cli.mjs"
    assert node and cli.is_file(), "run npm --prefix aicoder-tui ci first"
    proc = subprocess.run(
        [node, str(cli), str(TUI / "scripts" / "replay-run.ts"), str(path), *flags],
        capture_output=True, encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    lines = proc.stdout.splitlines()
    return json.loads(lines[-1]), lines[:-1]


def tui_view(state: dict, panel: list[str]) -> dict:
    return clean({
        "status": state["status"],
        "finish_reason": state["finishReason"],
        "model_calls": state["modelCalls"],
        "tool_calls": state["toolCalls"],
        "changed_files": sorted(state["changedFiles"]),
        "usage": state["usage"],
        "budget_stopped": (state.get("budget") or {}).get("stopped", ""),
        "panel": panel,
    })


def run_scenario(base: Path, name: str, **extra) -> dict:
    """One script, three views of the same kind of run: CLI, RPC (which also
    becomes the TUI fixture), and the session's event log."""
    spec = SCENARIOS[name]
    root = workspace(base, f"w4-{name}", spec["files"], spec.get("reads", 0))
    io = TranscriptIO(spec["confirm"])
    coder = h.make_coder(root, spec["responses"], io=io)
    result = h.run(coder, spec["goal"], **({"budget": spec["budget"]} if "budget" in spec else {}))
    cli = cli_view(result, io)

    root = workspace(base, f"w4-{name}-rpc", spec["files"], spec.get("reads", 0))
    rpc_result, notifications = h.rpc_run(
        root, spec["responses"], spec["goal"], approval=EDITS_OK,
        **({"budget": spec["budget"]} if "budget" in spec else {}),
    )
    fixture = FIXTURES / f"w4-run-{name}.jsonl"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in notifications),
                       encoding="utf-8", newline="\n")
    state, panel = replay(fixture)
    finished = terminal_events(root)
    return {
        "goal": spec["goal"],
        "script": [r.split("\n", 1)[0] for r in spec["responses"]],
        "cli": cli,
        "rpc": rpc_view(notifications),
        "event_log": {"run_finished_events": len(finished),
                      "status": finished[0]["status"] if finished else None,
                      "kinds": sorted({e["kind"] for e in h.events(root)})},
        "tui": tui_view(state, panel),
    }


USAGE_FIELDS = ("token_quality", "model_calls", "tool_calls", "input_tokens", "output_tokens",
                "model_attempts", "unknown_calls", "cost_usd")


def same_usage(a: dict, b: dict) -> bool:
    """The figures a reader sees, field by field (the wire also carries the
    pre-W4 `estimated` flag the TUI folds into `token_quality`)."""
    return all(a.get(f) == b.get(f) for f in USAGE_FIELDS)


def agree(view: dict) -> dict:
    """Do the event log, the CLI, the RPC stream and the TUI say the same
    thing about this run?"""
    cli, rpc, tui, log = view["cli"], view["rpc"], view["tui"], view["event_log"]
    return {
        "status": len({cli["status"], rpc["status"], tui["status"], log["status"]}) == 1,
        "changed_files": cli["changed_count"] == len(rpc["changed_files"]) == len(tui["changed_files"]),
        "usage": same_usage(rpc["usage"], tui["usage"]),
        "budget_stopped": rpc["budget_stopped"] == tui["budget_stopped"],
        "one_terminal_event": log["run_finished_events"] == 1,
        "seq_strictly_increasing": rpc["seq_strictly_increasing"],
    }


# ---------------------------------------------------------------------------
# environment
# ---------------------------------------------------------------------------


def tool_version(argv: list[str]) -> str:
    try:
        argv = [shutil.which(argv[0]) or argv[0], *argv[1:]]
        proc = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        return mask((proc.stdout + proc.stderr).strip().splitlines()[0])
    except (OSError, IndexError, subprocess.SubprocessError):
        return "not found"


def environment() -> None:
    versions = {}
    for dist in ("langgraph", "pytest", "litellm"):
        versions[dist] = importlib.metadata.version(dist)
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, encoding="utf-8").stdout.strip()
    save("environment.json", {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "packages": versions,
        "node": tool_version(["node", "--version"]),
        "npm": tool_version(["npm", "--version"]),
        "typescript": json.loads((TUI / "node_modules" / "typescript" / "package.json").read_text(encoding="utf-8"))["version"]
        if (TUI / "node_modules" / "typescript" / "package.json").is_file() else "not installed",
        "git": tool_version(["git", "--version"]),
        "head": head,
    })


# ---------------------------------------------------------------------------
# W4-1  the caps hold; the stop is budget_exhausted; terminal exactly once
# ---------------------------------------------------------------------------


def w4_1(tmp: Path) -> None:
    out: dict = {}

    root = workspace(tmp, "w4-1-model", reads_n=4)
    coder = h.make_coder(root, reads(4))
    requests = h.recording_cot(coder)
    result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=2))
    out["model_cap_2_third_call_requested"] = {
        **outcome(result), "model_calls_requested_by_script": 4, "model_calls_made": len(requests),
        "terminal_events": len(terminal_events(root)),
        "budget_exhausted": events_of(root, "budget_exhausted"),
    }

    root = workspace(tmp, "w4-1-reminder", reads_n=5)
    coder = h.make_coder(root, reads(4) + ["Done.", h.read("f4.txt")])
    requests = h.recording_cot(coder)
    result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=5))
    out["a_reminder_cannot_buy_a_call_past_the_cap"] = {
        **outcome(result), "model_calls_made": len(requests), "baseline_made": 6,
        "terminal_events": len(terminal_events(root)),
    }

    root = workspace(tmp, "w4-1-tool", reads_n=4)
    coder = h.make_coder(root, reads(4))
    requests = h.recording_cot(coder)
    result = h.run(coder, "read every file", budget=RunBudget(max_tool_calls=1))
    out["tool_cap_1"] = {
        **outcome(result), "tool_calls_requested_by_script": 4, "model_calls_made": len(requests),
        "terminal_events": len(terminal_events(root)),
        "tool_skipped": events_of(root, "tool_skipped"),
    }

    root = workspace(tmp, "w4-1-time", reads_n=4)
    clock = FakeClock(start=1000.0)
    coder = h.make_coder(root, reads(4))
    inner = coder.main_model.send_completion

    def slow(messages, stream=False):
        clock.advance(6.0)
        return inner(messages, stream=stream)

    coder.main_model.send_completion = slow
    requests = h.recording_cot(coder)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(budget_module, "monotonic", clock.monotonic)
        result = h.run(coder, "read every file", budget=RunBudget(max_seconds=10))
    out["time_budget_10s_6s_per_model_call_fake_clock"] = {
        **outcome(result), "model_calls_requested_by_script": 4, "model_calls_made": len(requests),
        "clock_at_end_seconds": clock.now - 1000.0, "terminal_events": len(terminal_events(root)),
    }

    root = workspace(tmp, "w4-1-default", {"calc.py": h.GOOD})
    script = []
    for content in (BROKEN, "def add(a, b):\n    return a + *\n", h.GOOD):
        script += [f"Changing.\n{h.write('calc.py', content)}", "Done."]
    coder = h.make_coder(root, script, confirm=[True] * 3)
    result = h.run(coder, "make add robust")
    out["default_budget_lets_the_repair_policy_finish"] = {
        **outcome(result), "repair_rounds": result.repair_rounds, "old_fixed_cap_was": 5,
    }

    root = workspace(tmp, "w4-1-langgraph", reads_n=40)
    coder = h.make_coder(root, reads(40))
    result = h.run(coder, "read every file", budget=RunBudget(max_model_calls=40))
    out["a_budget_of_40_through_the_graph"] = {
        **outcome(result), "graph_recursion_limit": budget_module.recursion_limit_for(40),
        "terminal_events": len(terminal_events(root)),
    }
    save("cases/W4-1.json", out)


# ---------------------------------------------------------------------------
# W4-2  no progress: a notice first, then a stop — and no false alarm
# ---------------------------------------------------------------------------


def searches(n: int) -> list[str]:
    return [f"Looking {i}.\n{h.search(NEEDLE)}" for i in range(n)]


def w4_2(tmp: Path) -> None:
    out: dict = {}

    root = workspace(tmp, "w4-2-search", {"a.txt": f"{NEEDLE} here\n", "b.txt": "nothing\n"})
    coder = h.make_coder(root, searches(6))
    h.register_params(coder, "search_files", ["path", "regex", "file_pattern"])
    requests = h.recording_cot(coder)
    result = h.run(coder, "find every needle", budget=RunBudget(max_model_calls=12))
    out["the_same_search_six_times"] = {
        **outcome(result), "identical_rounds_in_script": 6, "model_calls_made": len(requests),
        "stall_warnings": events_of(root, "stall_warning"),
        "notice_shown_to_the_model": requests[2][-1]["content"][:160],
        "terminal_events": len(terminal_events(root)),
    }

    root = workspace(tmp, "w4-2-setting", {"calc.py": h.GOOD})
    same = h.write("calc.py", h.GOOD)
    coder = h.make_coder(root, [f"Writing {i}.\n{same}" for i in range(8)], confirm=[True] * 8)
    result = h.run(coder, "change calc.py", budget=RunBudget(max_model_calls=12, max_stall_repeats=5))
    out["the_stop_point_is_the_setting_limit_5"] = {
        **outcome(result), "model_calls": result.usage.model_calls, "file_version_changed": bool(result.changed_files),
    }

    root = workspace(tmp, "w4-2-version", {"calc.py": h.GOOD})
    same = h.write("calc.py", h.GOOD)
    coder = h.make_coder(root, [f"Writing {i}.\n{same}" for i in range(6)], confirm=[True] * 6)
    inner = coder.main_model.send_completion

    def user_edits_between_rounds(messages, stream=False):
        out_text = inner(messages, stream=stream)
        if coder.main_model._call_idx == 3:  # after round 2, before round 3's write
            (root / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        return out_text

    coder.main_model.send_completion = user_edits_between_rounds
    requests = h.recording_cot(coder)
    result = h.run(coder, "change calc.py", budget=RunBudget(max_model_calls=12))
    out["control_a_new_file_version_resets_the_count"] = {
        **outcome(result), "model_calls_made": len(requests), "would_have_stopped_at_call": 3,
        "stall_warnings": len(events_of(root, "stall_warning")),
    }

    root = workspace(tmp, "w4-2-progress", {"calc.py": h.GOOD})
    script = []
    for i in range(6):
        script += [f"Edit {i}.\n" + h.edit("calc.py", "return a + b", f"return a + b + {i}"),
                   f"Back {i}.\n" + h.edit("calc.py", f"return a + b + {i}", "return a + b")]
    coder = h.make_coder(root, script, confirm=[True] * 12)
    result = h.run(coder, "change calc.py", budget=RunBudget(max_model_calls=20))
    out["control_rounds_that_keep_changing_files"] = {
        **outcome(result), "stall_warnings": len(events_of(root, "stall_warning")),
        "stall_repeats": result.budget["stall"]["repeats"],
    }
    save("cases/W4-2.json", out)


# ---------------------------------------------------------------------------
# W4-3  long tool output: within budget, and nothing the repair needs is lost
# ---------------------------------------------------------------------------


def text_of(m: dict) -> str:
    return m.get("content") or ""


def is_call(m: dict) -> bool:
    return m.get("role") == "assistant" and bool(m.get("tool_calls"))


def is_result(m: dict) -> bool:
    if m.get("role") == "tool":
        return True
    if m.get("role") == "user" and text_of(m).startswith("["):
        head = text_of(m).split("\n", 1)[0]
        return "Result:" in head or "FAILED:" in head
    return False


def pairing(messages: list[dict]) -> dict:
    stray = unanswered = 0
    open_call = False
    for i, m in enumerate(messages):
        if is_call(m):
            open_call = True
            if not (i + 1 < len(messages) and is_result(messages[i + 1])):
                unanswered += 1
        elif is_result(m):
            if not open_call:
                stray += 1
        else:
            open_call = False
    return {"stray_results": stray, "unanswered_calls": unanswered}


class SummaryModel:
    """Answers a summarization request without a script step; counts the calls."""

    name = "summary-model"
    info = {"max_input_tokens": WINDOW}

    def __init__(self, inner):
        self.inner, self.calls = inner, 0

    def token_count(self, messages):
        return self.inner.token_count(messages)

    def simple_send(self, messages):
        self.calls += 1
        return "(summary of the earlier messages)"


def sample(messages: list[dict], limit: int = 170) -> list[dict]:
    """A request as a reader can read it: role, size and the start of each
    message (the full 30 KB bodies are what got compacted, not the sample)."""
    return [{"role": m.get("role"), "chars": len(text_of(m)), "start": text_of(m)[:limit].replace("\n", "⏎")}
            for m in messages]


def w4_3(tmp: Path) -> None:
    out: dict = {}
    captured: list[tuple[list, list, object]] = []
    from aicoder.context import packer

    real_compact = packer.compact_messages

    def spy(messages, **kw):
        kept, report = real_compact(messages, **kw)
        if report.actions:
            captured.append((list(messages), list(kept), report))
        return kept, report

    for runner in ("cot", "fc"):
        root = workspace(tmp, f"w4-3-{runner}")
        for i in range(4):
            (root / f"big{i}.txt").write_text(
                "".join(f"line {j:04d} " + "x" * 90 + "\n" for j in range(280)), encoding="utf-8")
        monkeypatch = pytest.MonkeyPatch()
        if runner == "cot":
            script = [f"Reading {i}.\n" + h.read(f"big{i}.txt") for i in range(4)] + ["Done."]
            coder = h.make_coder(root, script)
            requests = h.recording_cot(coder)
        else:
            responses = [(f"Reading {i}.", [("read_file", {"path": f"big{i}.txt"})]) for i in range(4)] + [("Done.", [])]
            coder = h.make_coder(root, [])
            requests = h.use_function_calling(coder, monkeypatch, responses).requests
        coder.main_model.max_input_tokens = WINDOW
        summary = SummaryModel(coder.main_model)
        coder.summarizer = ChatSummary(models=[summary], max_tokens=RESERVE)
        try:
            with patch.object(packer, "compact_messages", spy), \
                 patch("aicoder.graph.nodes.compact_messages", spy):
                result = h.run(coder, GOAL_LONG, expect_change=False)
        finally:
            monkeypatch.undo()
        token_fn = coder.main_model.token_count
        out[f"{runner}_runner_four_28kb_reads"] = {
            "window_tokens": WINDOW, "reserve_tokens": RESERVE, "limit_tokens": WINDOW - RESERVE,
            "tool_output_budget_tokens": 8000,
            "requests": [{
                "tokens": token_fn(shown),
                "goal_present": any(m.get("role") == "user" and text_of(m) == GOAL_LONG for m in shown),
                "tool_results": sum(1 for m in shown if is_result(m)),
                "latest_result_intact": "line 0279" in text_of([m for m in shown if is_result(m)][-1]),
                **pairing(shown),
            } for shown in requests[1:]],
            "summary_model_calls": summary.calls,
            "status": result.status,
            "compactions": [{k: v for k, v in e.items() if k != "actions"} | {"actions": e["actions"][:6]}
                            for e in events_of(root, "compaction_applied")],
        }

    before, after, report = captured[0]
    save("samples/W4-3-before.txt", "\n\n".join(
        f"[{i}] {m.get('role')} ({len(text_of(m))} chars)\n{text_of(m)[:400]}" for i, m in enumerate(before)))
    save("samples/W4-3-after.txt", "\n\n".join(
        f"[{i}] {m.get('role')} ({len(text_of(m))} chars)\n{text_of(m)[:400]}" for i, m in enumerate(after)))
    out["before_after_sample"] = {
        "file": "samples/W4-3-before.txt, samples/W4-3-after.txt",
        "before_tokens": report.before_tokens, "after_tokens": report.after_tokens,
        "budget_tokens": report.budget_tokens, "tool_output_budget": report.tool_output_budget,
        "tool_output_tokens_after": report.tool_output_tokens_after,
        "kept": report.kept, "sections": report.sections, "over_budget": report.over_budget,
        "actions": report.actions,
        "before": sample(before), "after": sample(after),
    }
    save("cases/W4-3.json", out)


# ---------------------------------------------------------------------------
# W4-4 / W4-5  three scripts, three views; replays and late events; unknown usage
# ---------------------------------------------------------------------------


def w4_4(tmp: Path, views: dict) -> None:
    out: dict = {"scenarios": views, "agree": {name: agree(v) for name, v in views.items()}}

    # replays and late arrivals.  In production every run has its own event
    # store and its own progress builder; a replay is the same log fed again.
    roots = {name: tmp / f"w4-{name}-rpc" for name in SCENARIO_ORDER}
    logs = {name: h.events(root) for name, root in roots.items()}
    a, b = logs["success"], logs["failed"]

    def forward(progress: RunProgress, events: list[dict]) -> list[dict]:
        return [note for note in (progress.feed(e) for e in events) if note]

    first = forward(RunProgress(session_id="s"), a)
    again = forward(RunProgress(session_id="s"), a + a)  # the same log, replayed
    current = forward(RunProgress(session_id="s"), b)
    late = next(n for n in reversed(first) if n["method"] == "run/progress")
    last_first = [n for n in first if n["method"] == "run/progress"][-1]["params"]
    last_again = [n for n in again if n["method"] == "run/progress"][-1]["params"]
    out["replayed_and_late_events"] = {
        "events_in_run_a": len(a),
        "notifications_first_pass": len(first),
        "notifications_when_replayed": len(again),
        "counts_after_replay": {
            "model_calls": [last_first["model_calls"], last_again["model_calls"]],
            "tool_calls": [last_first["tool_calls"], last_again["tool_calls"]],
        },
        "usage_once": Usage.from_events(a).to_dict(),
        "usage_after_replay": Usage.from_events(a + a).to_dict(),
        "late_notification": {"method": late["method"], "run_id": late["params"]["run_id"],
                              "seq": late["params"]["seq"]},
        "current_run_first_notification": {"run_id": current[0]["params"]["run_id"], "seq": current[0]["params"]["seq"]},
        "how_the_tui_tells_them_apart": "(run_id, seq): a different run_id is a late arrival; "
                                        "a seq not above the last applied one is a replay",
        "tui_side": "aicoder-tui/tests/runFixtures.test.ts replays every fixture twice, interleaved "
                    "with a late progress event of the run before, and ends where the clean replay does",
    }
    out["replayed_and_late_events"]["usage_counts_not_doubled"] = (
        out["replayed_and_late_events"]["usage_once"] == out["replayed_and_late_events"]["usage_after_replay"])
    save("cases/W4-4.json", out)


def w4_5(tmp: Path, views: dict) -> None:
    out: dict = {"three_outcomes": {
        name: {
            "cli_run_line": v["cli"]["run_line"],
            "rpc_status": v["rpc"]["status"], "rpc_finish_reason": v["rpc"]["finish_reason"],
            "tui_panel": v["tui"]["panel"],
        } for name, v in views.items()}}
    out["three_outcomes"]["distinct"] = {
        surface: len({tuple(v[key]) if isinstance(v[key], list) else v[key] for v in out["three_outcomes"].values()
                       if isinstance(v, dict) and key in v}) == 3
        for surface, key in (("cli", "cli_run_line"), ("rpc", "rpc_status"), ("tui", "tui_panel"))
    }

    # no usage numbers at all: every request fails
    root = workspace(tmp, "w4-5-unknown")
    io = TranscriptIO()
    coder = h.make_coder(root, ["unused"], io=io)
    sent = []

    def boom(*_a, **_k):
        sent.append(1)
        raise RuntimeError("API down")

    coder.main_model.send_completion = boom
    coder.main_model.simple_send = boom
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("time.sleep", lambda _s: None)
        result = h.run(coder, "anything")
    rpc_root = workspace(tmp, "w4-5-unknown-rpc")
    coder = h.make_coder(rpc_root, ["unused"])
    coder.main_model.send_completion = boom
    coder.main_model.simple_send = boom
    import io as _io

    from aicoder.rpc_io import JsonRpcIO
    rpc = JsonRpcIO(reader=_io.StringIO(), writer=_io.StringIO())
    coder.io = rpc
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("time.sleep", lambda _s: None)
        h.run(coder, "anything")
    notes = [json.loads(line) for line in rpc.writer.getvalue().splitlines() if line.strip()]
    fixture = FIXTURES / "w4-run-unknown-usage.jsonl"
    fixture.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in notes), encoding="utf-8", newline="\n")
    state, panel = replay(fixture)
    out["no_usage_numbers_every_request_fails"] = {
        "requests_sent_to_provider": len(sent),
        "cli_usage_line": cli_view(result, io)["usage_line"],
        "rpc_usage": [n for n in notes if n.get("method") == "run/finished"][-1]["params"]["result"]["usage"],
        "tui_panel": panel,
        "shown_as_a_real_zero": any(" 0 in / 0 out" in line for line in panel + [cli_view(result, io)["usage_line"]]),
    }

    # a record without a usage section at all (a producer that reports none)
    source = FIXTURES / "w4-run-success.jsonl"
    stripped = tmp / "w4-5-no-usage-record.jsonl"
    lines = []
    for line in source.read_text(encoding="utf-8").splitlines():
        note = json.loads(line)
        if note.get("method") in ("run/finished", "run/progress"):
            note["params"].get("result", note["params"]).pop("usage", None)
            note["params"].get("result", note["params"]).pop("budget", None)
        lines.append(json.dumps(note, ensure_ascii=False))
    stripped.write_text("\n".join(lines) + "\n", encoding="utf-8")
    state, panel = replay(stripped)
    out["record_without_a_usage_section"] = {
        "tui_panel": panel,
        "usage_line": panel[-1],
        "shown_as_unknown": "tokens unknown" in panel[-1],
        "shown_as_a_real_zero": "0 in / 0 out" in panel[-1],
    }

    # the approval panel still decides: a refused write ends the run blocked
    root = workspace(tmp, "w4-5-rejected", {"calc.py": h.GOOD})
    asked = []

    def refuse(_approval_id, question):
        asked.append(question)
        return False

    result, notes = h.rpc_run(
        root, ["Writing.\n" + h.write("calc.py", "def add(a, b):\n    return a - b\n"), "Fine."],
        "change calc.py", answer=refuse)
    fixture = FIXTURES / "w4-run-rejected.jsonl"
    fixture.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in notes), encoding="utf-8", newline="\n")
    state, panel = replay(fixture)
    out["approval_refused_over_rpc"] = {
        "approval_requests": [n["params"] for n in notes if n.get("method") == "approval/request"],
        "file_unchanged": (root / "calc.py").read_text(encoding="utf-8") == h.GOOD,
        "status": result.status, "finish_reason": result.finish_reason,
        "tui_panel": panel,
        "status_bar_when_idle": f"● {state['status']}",
    }
    save("cases/W4-5.json", out)


# ---------------------------------------------------------------------------
# demo — a 90-second first-version demo (transcript + asciinema cast) and a
# sequence diagram, built from the fixtures of the three scripts
# ---------------------------------------------------------------------------


def frames_of(fixture: Path) -> list[tuple[str, list[str]]]:
    """(notification label, panel lines) for every applied notification."""
    state, lines = replay(fixture, "--all")
    frames, label, panel = [], "", []
    for line in lines:
        if line.startswith("--- "):
            if label:
                frames.append((label, panel))
            label, panel = line[4:].strip(" -"), []
        else:
            panel.append(line)
    if label:
        frames.append((label, panel))
    assert frames, "no frames"
    return frames


def screen(title: str, goal: str, status: str, panel: list[str]) -> str:
    width = 78
    bar = "─" * (width - len(title) - 3)
    head = f" AiCoder · {title} ╶{bar}╴\n\n  ▸ You        {goal}\n  ◂ Assistant   …\n\n"
    body = "  ┌ run ──────────────────────────────────────────────────┐\n"
    for line in panel:
        body += "  │ " + line[:width - 6].ljust(width - 6) + " │\n"
    body += "  └───────────────────────────────────────────────────────┘\n\n"
    body += f"  ACT │ scripted model │ {status}\n"
    return head + body


def demo() -> None:
    import time as _time

    titles = {"success": "① 修改后必需检查通过（成功）",
              "failed": "② 检查失败 → 提示修复 → 仍失败（失败）",
              "budget": "③ 模型调用上限设为 2，第三次仍要调用（预算耗尽）"}
    total, chunks = 0, []
    for name in SCENARIO_ORDER:
        frames = frames_of(FIXTURES / f"w4-run-{name}.jsonl")
        chunks.append((name, frames))
        total += len(frames) + 1
    intro_seconds, total_seconds = 4.0, 90.0
    step = (total_seconds - intro_seconds) / max(total, 1)

    cast = [json.dumps({"version": 2, "width": 82, "height": 24, "env": {"SHELL": "", "TERM": "xterm-256color"},
                        "timestamp": int(_time.time())})]
    transcript: list[str] = [
        "# W4 首版演示（90 秒）",
        "",
        "三个脚本各跑一次真实运行时（只替换模型）。面板内容由 TUI 的真实 `runStore` / `runView` 计算",
        "（`aicoder-tui/scripts/replay-run.ts` 回放后端实际发出的通知）；外框和节奏是示意。",
        "每帧之间的间隔是为阅读放慢的——真实运行时每个脚本约 1 秒跑完。",
        "",
    ]
    t = 0.0
    cast.append(json.dumps([round(t, 3), "o",
                            "AiCoder — W4 first-version demo (90 s)\r\nthree scripts, scripted model, real runtime\r\n"]))
    t = intro_seconds
    for name, frames in chunks:
        view_goal = SCENARIOS[name]["goal"]
        transcript += [f"## {titles[name]}", "", f"任务：`{view_goal}`", ""]
        for label, panel in frames:
            status = "◐ streaming" if "run/finished" not in label else f"● {panel[0].split(' ')[1]}"
            text = "\x1b[2J\x1b[H" + screen(titles[name], view_goal, status, panel)
            cast.append(json.dumps([round(t, 3), "o", text], ensure_ascii=False))
            transcript += [f"### {label}", "", "```", *panel, "```", ""]
            t += step
        t += step
    save("demo/w4-demo.cast", "\n".join(cast) + "\n")
    save("demo/w4-demo.md", "\n".join(transcript) + "\n")

    # sequence diagram of the "failed" script, from what was really sent
    notes = [json.loads(line) for line in (FIXTURES / "w4-run-failed.jsonl").read_text(encoding="utf-8").splitlines()]
    lines = ["# 时序图：脚本②（检查失败 → 修复提示 → 仍失败）", "",
             "由 `w4_evidence.py` 按后端实际发出的通知顺序生成（`aicoder-tui/tests/fixtures/w4-run-failed.jsonl`）。",
             "", "```mermaid", "sequenceDiagram", "    autonumber",
             "    participant U as 用户 / TUI", "    participant B as 后端 JsonRpcIO",
             "    participant R as 运行时（图）", "    participant M as 模型（脚本）", "    participant V as 验证器"]
    step_of = {"run/started": "B->>U: run/started (run_id, seq)",
               "run/finished": "B->>U: run/finished：终态（status、原因、用量）",
               "verification/result": "B->>U: verification/result：检查结果",
               "run/progress": None}
    for note in notes:
        method, params = note.get("method"), note.get("params") or {}
        if method == "input/submit":
            lines.append("    U->>B: input/submit「break calc.py」")
        elif method == "run/started":
            lines += ["    B->>R: run_turn", "    R->>B: run_started", "    B->>U: run/started（run_id、预算）"]
        elif method == "run/progress":
            detail = (params.get("detail") or "").replace("\n", " ")[:60]
            step = params.get("step")
            actor = {"model": "M", "tool": "M", "verifying": "V"}.get(step, "R")
            arrow = f"{actor}-->>R: {step}" if actor != "R" else f"R->>B: {step}"
            lines.append(f"    {arrow}：{detail}" if detail else f"    {arrow}")
            lines.append("    B->>U: run/progress（seq、计数、改动、检查、用量、预算）")
        elif method == "verification/result":
            check = params.get("check") or {}
            lines.append(f"    V-->>R: {check.get('task_id')} {check.get('status')}")
            lines.append("    B->>U: verification/result")
        elif method == "run/finished":
            result = params.get("result") or {}
            lines.append(f"    R->>B: run_finished：{result.get('status')} / {result.get('finish_reason')}")
            lines.append("    B->>U: run/finished（终态，恰好一次）")
        elif method == "status/update" and params.get("phase") == "idle":
            lines.append("    B->>U: status/update idle（只表示空闲，不表示结局）")
    lines += ["```", ""]
    save("demo/sequence-diagram.md", "\n".join(lines))


# ---------------------------------------------------------------------------
# raw test outputs
# ---------------------------------------------------------------------------

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TEXT_ARTIFACTS = ("full_pytest_after_changes.txt", "tui_checks.txt", "ruff_gate.txt", "baseline_pytest_after_changes.txt")


def tests_output() -> None:
    """The W4 test modules and the TUI's store tests."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "aicoder/tests/test_run_budget.py", "aicoder/tests/test_rpc_e2e.py",
         "aicoder/tests/test_context_packer.py", "aicoder/tests/test_completion.py"],
        capture_output=True, encoding="utf-8", errors="replace",
    )
    save("w4_tests_output.txt", ANSI.sub("", proc.stdout + proc.stderr) + f"\nexit={proc.returncode}\n")


def sanitize_text_artifacts() -> None:
    for name in TEXT_ARTIFACTS:
        path = HERE / name
        if path.exists():
            text = ANSI.sub("", path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n"))
            path.write_text(mask(text), encoding="utf-8", newline="\n")
            leaks = [raw for raw, _ in private_pairs() if raw in path.read_text(encoding="utf-8")]
            assert not leaks, f"{name} would leak private paths: {leaks!r}"


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="w4-evidence-"))
    environment()
    w4_1(tmp)
    w4_2(tmp)
    w4_3(tmp)
    views = {name: run_scenario(tmp, name) for name in SCENARIO_ORDER}
    w4_4(tmp, views)
    w4_5(tmp, views)
    demo()
    tests_output()
    sanitize_text_artifacts()
    print("cases:", sorted(p.name for p in (HERE / "cases").iterdir()))
    print("fixtures:", sorted(p.name for p in FIXTURES.glob("w4-run-*.jsonl")))


if __name__ == "__main__":
    main()
