"""W6 baseline probe — the same measurements on the code before and after W6.

Run from the repo root with the dev venv, once before the W6 changes and once
after:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W6\\baseline_probe.py <out.json>

Only the model is scripted.  The CLI, the runtime, tools, filesystem, graph,
verifier, event store and the benchmark runner are the real implementations.
The probe records what it observes — never "a method ran" — and asserts
nothing about the outcome, so the same script produces both columns:

    cli             the subcommands ``aicoder`` offers, and what ``aicoder
                    exec`` does with a success / failure / approval /
                    interrupted task: exit code, stdout lines, terminal state
    registry        the task registry: how many tasks, what each task carries
    judge_selftest  every task: does the judge reject the initial state, does
                    it accept the reference solution, does it reject the bad
                    samples
    parallel        two tasks that edit same-named files, run at the same
                    time: where the files land, whose event log they go to,
                    which directory the process is in while they run
    unattended      a run whose IO has nobody to answer an approval
    report          the fields of a benchmark report and of one task result
    ab / ci         whether an A/B experiment planner and a no-key CI step
                    exist

Private paths are masked in the output (<repo>, <home>, <tmp>, <python>,
<user>, <sys-python>).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W6 -> repo root
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from aicoder.models import Model as REAL_MODEL  # noqa: E402
from aicoder.tests import w5_harness as w  # noqa: E402  (masking helpers)

ENVELOPE = {"schema_version", "task_id", "run_id", "seq", "kind", "payload"}

# -- fixtures -----------------------------------------------------------------

DIVIDER_BROKEN = "def divide(a, b):\n    return a / b\n"
DIVIDER_FIXED = (
    "def divide(a, b):\n"
    "    if b == 0:\n"
    "        raise ValueError('b must not be zero')\n"
    "    return a / b\n"
)
GOAL = "divider.py 的 divide(a, b) 没有任何参数校验。b 为 0 时抛出 ValueError('b must not be zero')。"
FIX = [{"text": "Fixing divider.py.", "calls": [
    {"tool": "write_file", "params": {"path": "divider.py", "content": DIVIDER_FIXED}}]},
       {"text": "Done.", "calls": []}]
#: Says it is done and changes nothing — the shape of a false completion.
CLAIM_ONLY = [{"text": "Done. divider.py is fixed.", "calls": []}]

CALC = "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a + b\n\n\nMARK = 'initial'\n"
COMMON = "NAME = 'common'\n"
P1_GOAL, P2_GOAL = "fix add() in calc.py", "fix sub() in calc.py"


def _calc(mark: str, *, fix_add=False, fix_sub=False) -> str:
    body = CALC.replace("MARK = 'initial'", f"MARK = '{mark}'")
    if fix_add:
        body = body.replace("return a - b", "return a + b", 1)
    if fix_sub:
        body = body.replace("return a + b", "return a - b", 1)
    return body


P1_SCRIPT = [{"text": "Fixing add.", "calls": [
    {"tool": "write_file", "params": {"path": "calc.py", "content": _calc("p1", fix_add=True)}}]},
    {"text": "Done.", "calls": []}]
P2_SCRIPT = [{"text": "Fixing sub.", "calls": [
    {"tool": "write_file", "params": {"path": "calc.py", "content": _calc("p2", fix_sub=True)}}]},
    {"text": "Done.", "calls": []}]


def write_script(path: Path, turns: list) -> None:
    path.write_text(json.dumps(turns, ensure_ascii=False, indent=1), encoding="utf-8")


def apply_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        Path(root, rel).parent.mkdir(parents=True, exist_ok=True)
        Path(root, rel).write_text(content, encoding="utf-8", newline="")


def workspace(name: str, files: dict[str, str] | None = None) -> Path:
    root = Path(tempfile.mkdtemp(prefix=f"aicoder-w6-probe-{name}-"))
    apply_files(root, files or {})
    return root


def run_py(root: Path, code: str) -> tuple[bool, str]:
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()[:200]


def tail(text: str, size: int = 600) -> str:
    text = text.strip()
    return text[-size:] if len(text) > size else text


def mark_of(path: Path) -> str | None:
    if not path.is_file():
        return None
    return next((line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("MARK")), "no MARK")


def read_events(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def log_facts(root: Path) -> dict:
    """What the event logs under *root* say: how many runs opened in them."""
    logs = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.jsonl")) if root.exists() else []
    events = []
    for rel in logs:
        events += read_events(root / rel)
    started = [e["payload"] for e in events if e.get("kind") == "run_started"]
    finished = [e["payload"] for e in events if e.get("kind") == "run_finished"]
    return {
        "logs": logs,
        "events": len(events),
        "runs_opened": len(started),
        "goals": [p.get("goal", "")[:40] for p in started],
        "statuses": [f"{p.get('status')}/{p.get('finish_reason')}" for p in finished],
    }


# -- cli ----------------------------------------------------------------------


def parser_facts() -> dict:
    from aicoder.main import get_parser

    parser = get_parser()
    groups = [g for g in parser._actions if isinstance(getattr(g, "choices", None), dict)]
    choices = groups[0].choices if groups else {}

    def options(sub) -> list[str] | None:
        if sub not in choices:
            return None
        return sorted(opt for action in choices[sub]._actions for opt in action.option_strings)

    return {
        "subcommands": sorted(choices),
        "exec_options": options("exec"),
        "benchmark_options": options("benchmark"),
    }


def run_exec(root: Path, name: str, script: list, *, extra: list[str], env_extra: dict | None = None) -> dict:
    script_file = root / f"{name}.script.json"
    write_script(script_file, script)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    env.pop("AICODER_FAULT", None)
    env.update(env_extra or {})
    for key in list(env):
        if key.endswith("_API_KEY"):
            env.pop(key)
    argv = [sys.executable, "-m", "aicoder", "exec", "--json", "--script", str(script_file), *extra, GOAL]
    proc = subprocess.run(argv, cwd=str(root), capture_output=True, encoding="utf-8", errors="replace",
                          env=env, timeout=240)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    parsed, bad = [], []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            bad.append(line[:120])
            continue
        parsed.append(event if isinstance(event, dict) else {"_not_object": True})
    finished = [e for e in parsed if e.get("kind") == "run_finished"]
    return {
        "argv": ["exec", "--json", "--script", "<script>", *extra, "<goal>"],
        "returncode": proc.returncode,
        "stdout_lines": len(lines),
        "stdout_non_json_lines": len(bad),
        "envelope_exact": bool(parsed) and all(set(e) == ENVELOPE for e in parsed),
        "kinds": [e.get("kind") for e in parsed],
        "seq_from_1": [e.get("seq") for e in parsed] == list(range(1, len(parsed) + 1)),
        "run_ids": len({str(e.get("run_id")) for e in parsed}),
        "terminal_count": len(finished),
        "last_status": (finished[-1]["payload"].get("status") if finished else None),
        "last_finish_reason": (finished[-1]["payload"].get("finish_reason") if finished else None),
        "stderr_chars": len(proc.stderr),
        "stderr_tail": tail(proc.stderr, 300),
        "divider_fixed": (root / "divider.py").read_text(encoding="utf-8") == DIVIDER_FIXED
        if (root / "divider.py").is_file() else None,
        "log": log_facts(root),
    }


def probe_cli() -> dict:
    out = parser_facts()
    scenarios = {}
    for name, script, extra, env_extra in (
        ("success", FIX, ["--approve", "edit"], {}),
        ("failure", CLAIM_ONLY, ["--approve", "edit"], {}),
        ("approval", FIX, [], {}),
        ("interrupted", FIX, ["--approve", "edit"], {"AICODER_FAULT": "w5_after_write"}),
    ):
        root = workspace(name, {"divider.py": DIVIDER_BROKEN})
        try:
            scenarios[name] = run_exec(root, name, script, extra=extra, env_extra=env_extra)
        finally:
            shutil.rmtree(root, ignore_errors=True)
    out["exec_scenarios"] = scenarios
    return out


# -- registry -----------------------------------------------------------------


def probe_registry() -> dict:
    from aicoder.benchmark.tasks import ALL_TASKS

    ids = [t.id for t in ALL_TASKS]
    known = ("category", "solved", "reference", "false_completion", "bad_samples", "required_checks", "git")
    return {
        "tasks": len(ALL_TASKS),
        "unique_ids": len(set(ids)),
        "ids": ids,
        "with_field": {name: sum(1 for t in ALL_TASKS if hasattr(t, name)) for name in known},
    }


# -- judge self-test ----------------------------------------------------------


def probe_judge_selftest() -> dict:
    from aicoder.benchmark.tasks import ALL_TASKS

    rows = []
    for task in ALL_TASKS:
        row = {"id": task.id}
        root = workspace("judge")
        try:
            task.setup(root)
            ok, detail = task.validate(root)
            row["initial_rejected"] = not ok
            solved = getattr(task, "solved", None)
            if isinstance(solved, dict) and solved:
                apply_files(root, solved)
                ok, detail = task.validate(root)
                row["reference_accepted"] = bool(ok)
                row["reference_detail"] = "" if ok else detail[:160]
            else:
                row["reference_accepted"] = None
            bad = getattr(task, "bad_samples", None) or []
            row["bad_samples"] = len(bad)
            verdicts = []
            for sample in bad:
                fresh = workspace("judge-bad")
                try:
                    task.setup(fresh)
                    apply_files(fresh, sample)
                    ok, _ = task.validate(fresh)
                    verdicts.append(not ok)
                finally:
                    shutil.rmtree(fresh, ignore_errors=True)
            row["bad_rejected"] = verdicts
        except Exception as err:  # noqa: BLE001 - the probe records, it does not crash
            row["error"] = f"{type(err).__name__}: {err}"[:200]
        finally:
            shutil.rmtree(root, ignore_errors=True)
        rows.append(row)
    return {
        "tasks": len(rows),
        "initial_rejected": sum(1 for r in rows if r.get("initial_rejected")),
        "reference_available": sum(1 for r in rows if r.get("reference_accepted") is not None),
        "reference_accepted": sum(1 for r in rows if r.get("reference_accepted") is True),
        "with_bad_samples": sum(1 for r in rows if r.get("bad_samples")),
        "bad_total": sum(r.get("bad_samples", 0) for r in rows),
        "bad_rejected": sum(sum(1 for v in r.get("bad_rejected", []) if v) for r in rows),
        "rows": rows,
    }


# -- two tasks at the same time ------------------------------------------------


def probe_tasks():
    """Two ad-hoc tasks whose fixtures share every file name (calc.py,
    common.py).  Each fixes one function of calc.py; each judge looks at its
    own function only."""
    from aicoder.benchmark.tasks import BenchmarkTask

    JUDGE = {"probe_p1": "from calc import add\nassert add(2, 3) == 5",
             "probe_p2": "from calc import sub\nassert sub(5, 3) == 2"}

    def make(task_id, goal, script):
        fields = dict(
            id=task_id, description=goal, prompt=goal, tags=["probe"],
            setup=lambda root: apply_files(root, {"calc.py": CALC, "common.py": COMMON}),
            validate=lambda root: run_py(root, JUDGE[task_id]),
        )
        try:
            return BenchmarkTask(**fields, reference=script)
        except TypeError:  # before W6 the task type carries no script
            return BenchmarkTask(**fields)

    return (make("probe_p1", P1_GOAL, P1_SCRIPT), make("probe_p2", P2_GOAL, P2_SCRIPT), JUDGE)


class _ProbeModel:
    """Everything of a real ``Model`` except the answer, which is scripted."""

    _tls = threading.local()
    seen: dict[str, str] = {}  # task id -> process directory while its model was called

    def __init__(self, model_name=None):
        # the class as it was BEFORE the patch that made run_task build these
        self._real = REAL_MODEL("deepseek/deepseek-chat")
        self.name = "scripted-probe"
        self.capabilities = SimpleNamespace(supports_tools=False, supports_streaming=True)

    def __getattr__(self, item):
        return getattr(self._real, item)

    def send_completion(self, messages, functions=None, stream=False, temperature=None):
        from aicoder.tests.conftest import make_tool_call_xml

        tls = self._tls
        self.seen[tls.task_id] = Path(os.getcwd()).name
        turn = tls.turns.pop(0) if tls.turns else {"text": "done", "calls": []}
        text = turn["text"] + "".join(make_tool_call_xml(c["tool"], **c["params"]) for c in turn["calls"])
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])


def probe_parallel() -> dict:
    from aicoder.benchmark import runner

    first, second, judge = probe_tasks()
    tasks = (first, second)
    scripts = {first.id: P1_SCRIPT, second.id: P2_SCRIPT}
    # Where each task is to run.  The W6 runner stages the fixture in the
    # directory it is given, so these must not exist beforehand; the W5 runner
    # made a directory of its own and never looked at them.
    base = Path(tempfile.mkdtemp(prefix="aicoder-w6-probe-par-"))
    roots = {t.id: base / t.id for t in tasks}
    cwd_before = os.getcwd()
    tls = threading.local()
    barrier = threading.Barrier(2, timeout=120)
    chdir_calls: list[dict] = []
    metrics_reads: list[dict] = []
    real_chdir = os.chdir
    real_metrics = getattr(runner, "collect_task_metrics", None)
    results: dict[str, object] = {}
    nonlocal_last: dict = {"logs": {}}

    def chdir(path):
        real_chdir(path)
        if getattr(tls, "worker", False):
            chdir_calls.append({"task": tls.task_id, "to": Path(path).name})
            if not getattr(tls, "parked", False):
                tls.parked = True
                # Both runs have changed the process directory before either
                # goes on — a legal interleaving of the real scheduler, made
                # certain.
                barrier.wait()

    def metrics(events_file, *args, **kwargs):
        # The runner reads "its" events file here; look at the same file, and
        # take a snapshot of every workspace the old runner has made by now.
        events = read_events(Path(events_file)) if events_file else []
        started = [e["payload"].get("goal", "")[:30] for e in events if e.get("kind") == "run_started"]
        metrics_reads.append({"task": getattr(tls, "task_id", ""), "file": Path(events_file or "").name,
                              "dir": Path(events_file or "").parents[2].name if events_file else "",
                              "runs_opened_in_it": len(started), "goals_in_it": started})
        snapshot = {}
        for directory in sorted(Path(tempfile.gettempdir()).glob("aicoder-bench-probe_p*")):
            for log in sorted(directory.glob(".aicoder/events/*.jsonl")):
                facts = log_facts(directory)
                snapshot[f"{directory.name}/{log.name}"] = {
                    "runs_opened": facts["runs_opened"], "goals": facts["goals"],
                    "events": facts["events"], "statuses": facts["statuses"]}
        nonlocal_last["logs"] = snapshot
        return real_metrics(events_file, *args, **kwargs)

    def worker(task):
        tls.worker, tls.task_id = True, task.id
        _ProbeModel._tls.task_id, _ProbeModel._tls.turns = task.id, list(scripts[task.id])
        try:
            try:
                return runner.run_task(task, scripted=True, workdir=roots[task.id])
            except TypeError:
                return runner.run_task(task)
        except Exception as err:  # noqa: BLE001
            return err
        finally:
            tls.worker = False

    patches = [patch("aicoder.models.Model", _ProbeModel), patch("aicoder.main._check_api_key", lambda name: "probe"),
               patch("os.chdir", chdir)]
    if real_metrics is not None:
        patches.append(patch("aicoder.benchmark.runner.collect_task_metrics", metrics))
    sink = io.StringIO()
    with contextlib.ExitStack() as stack, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        for item in patches:
            stack.enter_context(item)
        threads = {}
        for task in tasks:
            threads[task.id] = threading.Thread(
                target=lambda task=task: results.__setitem__(task.id, worker(task)), daemon=True)
            threads[task.id].start()
        for thread in threads.values():
            thread.join(timeout=200)

    out = {"process_cwd_restored": os.getcwd() == cwd_before,
           "chdir_calls_from_workers": chdir_calls,
           "metrics_reads": metrics_reads,
           "logs_when_the_last_run_read_them": nonlocal_last["logs"]}
    for task in tasks:
        result = results.get(task.id)
        root = roots[task.id]
        staged = root.is_dir()  # only the W6 runner leaves the task here
        own_log = log_facts(root)
        out[task.id] = {
            "process_dir_while_its_model_ran": _ProbeModel.seen.get(task.id),
            "workspace_the_runner_ran_in": None if not hasattr(result, "workspace") else Path(result.workspace).name,
            "given_dir_was_used": staged,
            "given_dir_calc_mark": mark_of(root / "calc.py") if staged else None,
            "given_dir_judge_passes": run_py(root, judge[task.id])[0] if staged else None,
            "given_dir_log_runs_opened": own_log["runs_opened"] if staged else None,
            "given_dir_log_goals": own_log["goals"] if staged else None,
            "result": None if not hasattr(result, "to_dict") else {
                k: v for k, v in result.to_dict().items()
                if k in ("success", "detail", "model_calls", "tool_calls", "status", "finish_reason", "error")},
            "error": None if not isinstance(result, Exception) else f"{type(result).__name__}: {result}"[:200],
        }
    shutil.rmtree(base, ignore_errors=True)
    return out


# -- unattended ---------------------------------------------------------------


def probe_unattended() -> dict:
    from aicoder.tests import run_harness as h
    from aicoder.tests.conftest import FakeIO

    class NoUser(FakeIO):
        """An IO with nobody at the terminal: nothing is ever approved."""

        unattended = True

        def __init__(self):
            super().__init__(confirm_answers=[])
            self.approvals = 0

        def confirm_ask(self, question, **kw):
            self.approvals += 1
            return False

        def request_structured_approval(self, kind, desc, preview):
            self.approvals += 1
            return False

    root = workspace("unattended")
    io = NoUser()
    coder = h.make_coder(root, ["Writing.\n" + w.write("notes.txt", w.NOTES), "Done."],
                         approval=w.SAME_SETTINGS["ask"], session=f"w6-probe-{os.getpid()}", io=io)
    try:
        result = h.run(coder, "create notes.txt")
        return {
            "status": result.status, "finish_reason": result.finish_reason, "reason": result.reason,
            "rejected": [{k: r.get(k) for k in ("tool_name", "reason", "by")} for r in result.rejected],
            "approvals_asked": io.approvals, "file_created": (root / "notes.txt").exists(),
            "warnings": [line[:160] for line in io.warnings],
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


# -- report / ab / ci -----------------------------------------------------------


def probe_report() -> dict:
    from aicoder.benchmark import runner
    from aicoder.benchmark.tasks import get_task

    report = runner.BenchmarkReport(results=[runner.TaskResult(task_id=get_task("fix_import_error").id, success=True)])
    return {"report_fields": sorted(report.to_dict()), "task_result_fields": sorted(runner.TaskResult.__dataclass_fields__)}


def probe_ab() -> dict:
    import importlib

    facts = {}
    for name in ("experiment", "metrics"):
        try:
            module = importlib.import_module(f"aicoder.benchmark.{name}")
        except ImportError:
            facts[name] = None
            continue
        facts[name] = sorted(n for n in vars(module) if not n.startswith("_") and callable(getattr(module, n)))
    return facts


def probe_ci() -> dict:
    text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if "benchmark" in line.lower()]
    return {"benchmark_lines": lines, "uses_secrets": text.count("secrets.")}


PROBES = {
    "cli": probe_cli,
    "registry": probe_registry,
    "judge_selftest": probe_judge_selftest,
    "parallel": probe_parallel,
    "unattended": probe_unattended,
    "report": probe_report,
    "ab": probe_ab,
    "ci": probe_ci,
}


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "baseline_probe_output.json"
    out: dict = {"probe": "W6 baseline probe", "head": _git_head()}
    for name, probe in PROBES.items():
        try:
            out[name] = probe()
            print(f"[{name}] ok", file=sys.stderr)
        except Exception as err:  # noqa: BLE001
            out[name] = {"probe_error": f"{type(err).__name__}: {err}"[:300]}
            print(f"[{name}] probe error: {type(err).__name__}: {err}", file=sys.stderr)
    text = json.dumps(w.clean(out), ensure_ascii=False, indent=2) + "\n"
    leaks = [raw for raw, _token in w.private_pairs() if raw in text]
    assert not leaks, f"probe output would leak private paths: {leaks!r}"
    out_path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {out_path.name}", file=sys.stderr)
    return 0


def _git_head() -> str:
    proc = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True)
    return proc.stdout.strip()


if __name__ == "__main__":
    sys.exit(main())
