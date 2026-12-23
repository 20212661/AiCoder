"""AiCoder's demos — each from a clean sample, no key, no network (W8 / H22).

    python demos/run_demo.py 1                the order query: from the request to the acceptance
    python demos/run_demo.py 2                the model says "done" too early: the check fails, the repair passes
    python demos/run_demo.py 3                interrupted after a write; the resume finds the user's edit
    python demos/run_demo.py all --rounds 2   the three demos, twice in a row, each time from a clean sample
    python demos/run_demo.py 4                the negative case kept next to the recording: "done", never repaired

What is real, and what is not
-----------------------------
Every step is a real ``aicoder exec --json`` process (docs/exec-protocol.md)
on a fresh copy of a sample: the tools, the graph, the verifier, the event
store and the recovery are the shipped implementations, and "the process was
interrupted" means it really ended itself with ``os._exit(137)``.  Only the
model is replaced — by a script (``aicoder/scripted.py``), so a demo needs no
API key and no network and ends the same way every time.  A scripted run is
never a model result: it shows what the runtime does with a given sequence of
model answers.

Each demo states its input, what it expects, how it resets, and what it saw;
the evidence of a run lands under ``--out`` (events, log, final diff, the
external judge's output, and the expectations with pass / fail).  The exit
code is 0 only when every expectation held.  Private paths are masked in
every saved file; a saved file that still contained one fails the run.

Demos 1, 2 and 4 need a JDK (17+) and, the first time, the network for the
Maven wrapper; demo 3 needs nothing but Python and Git.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ACCEPTANCE = REPO / "examples" / "order-service-acceptance"
ORDER_SAMPLE = REPO / "examples" / "order-service"

MODEL_NOTE = "scripted model — not a model result"

GIT = ["git", "-c", "user.name=AiCoder Demo", "-c", "user.email=demo@aicoder.invalid",
       "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]

#: What a saved file must never contain: a key, or a path of this machine.
KEY_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
)


# ---------------------------------------------------------------------------
# masking
# ---------------------------------------------------------------------------


def private_pairs() -> list[tuple[str, str]]:
    """(private string, token), longest first — the temp directory is inside
    the home directory and must go before it."""
    home = str(Path.home())
    base_python = str(Path(getattr(sys, "_base_executable", sys.executable)).parent)
    pairs = [
        (str(REPO), "<repo>"),
        (sys.executable, "<python>"),
        (base_python, "<sys-python>"),
        (tempfile.gettempdir(), "<tmp>"),
        (home, "<home>"),
        (os.environ.get("JAVA_HOME", ""), "<jdk>"),
        (os.environ.get("USERNAME") or os.environ.get("USER") or "", "<user>"),
        (os.environ.get("COMPUTERNAME", ""), "<host>"),
    ]
    return sorted((pair for pair in pairs if pair[0] and len(pair[0]) > 3), key=lambda p: -len(p[0]))


def mask(text: str) -> str:
    for raw, token in private_pairs():
        for form in (raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")):
            text = text.replace(form, token)
    return text


def leaks(text: str) -> list[str]:
    """Why *text* may not be saved: a private path or something key-shaped."""
    found = [raw for raw, _ in private_pairs() if raw in text]
    found += [pattern.search(text).group(0) for pattern in KEY_PATTERNS if pattern.search(text)]
    return found


def save(path: Path, content) -> None:
    """Write an artifact, masked; refuse one that would leak."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2, default=str) + "\n"
    text = mask(content)
    remaining = leaks(text)
    if remaining:
        raise RuntimeError(f"{path.name} would leak: {remaining!r}")
    path.write_text(text, encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(f"demo_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest_on_disk(text: str) -> str:
    """sha256 of what a text-mode write of *text* puts on this OS."""
    return hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8")).hexdigest()


def digest_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def normalized(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.is_file() else ""


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(GIT + list(args), cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
    return proc.stdout


def remove_tree(path: Path) -> None:
    """``shutil.rmtree`` that also removes what Git left read-only (its
    object files), and does not fail on what is already gone."""
    def retry(function, target, _info):
        try:
            os.chmod(target, stat.S_IWRITE)
            function(target)
        except OSError:
            pass

    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def fresh_repository(target: Path) -> None:
    """An independent Git repository around the sample: a run with a
    repository records a baseline of the user's uncommitted files (W5)."""
    target.mkdir(parents=True, exist_ok=True)
    (target / ".gitignore").write_text("target/\n.aicoder/\n__pycache__/\n", encoding="utf-8", newline="\n")
    for args in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "initial")):
        subprocess.run(GIT + list(args), cwd=str(target), check=True, capture_output=True, timeout=120)


def child_env(*, fault: str = "") -> dict[str, str]:
    """What an ``aicoder exec`` process gets: no leftover fault point, no key
    (a scripted run cannot reach a provider even by accident), UTF-8 pipes."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("AICODER_FAULT", "AICODER_LANGGRAPH_CHECKPOINT") and not k.endswith("_API_KEY")}
    if fault:
        env["AICODER_FAULT"] = fault
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


# ---------------------------------------------------------------------------
# one exec process, read the way a caller reads it (docs/exec-protocol.md)
# ---------------------------------------------------------------------------


@dataclass
class Process:
    argv: list[str]
    exit_code: int
    seconds: float
    stdout: str                 # as written, masked
    stderr: str                 # as written, masked
    events: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def interrupted(self) -> bool:
        """No terminal state: the process did not end normally."""
        return not any(e["kind"] == "run_finished" for e in self.events)

    @property
    def result(self) -> dict:
        """The terminal RunResult, or {}."""
        return dict(self.events[-1]["payload"]) if self.events and self.events[-1]["kind"] == "run_finished" else {}

    def of_kind(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["kind"] == kind]

    def command(self) -> str:
        return mask(subprocess.list2cmdline([Path(self.argv[0]).name, *self.argv[1:]]))


def read_stream(stdout: str) -> tuple[list[dict], list[str]]:
    """The stream's contract, checked independently of aicoder: one JSON
    object per line with the fixed envelope, ``seq`` growing by one, the
    first line ``run_started``, at most one terminal state and last."""
    events: list[dict] = []
    problems: list[str] = []
    previous = 0
    for number, raw in enumerate(stdout.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            problems.append(f"line {number}: not JSON")
            continue
        if not isinstance(event, dict) or tuple(event) != ("schema_version", "task_id", "run_id", "seq", "kind", "payload"):
            problems.append(f"line {number}: not the fixed envelope")
            continue
        seq = event["seq"]
        if not isinstance(seq, int) or (previous and seq != previous + 1):
            problems.append(f"line {number}: seq {seq!r} does not follow {previous}")
        previous = seq if isinstance(seq, int) else previous
        events.append(event)
    if events:
        if events[0]["kind"] != "run_started":
            problems.append(f"first line is {events[0]['kind']}, not run_started")
        terminals = [e for e in events if e["kind"] == "run_finished"]
        if len(terminals) > 1:
            problems.append(f"{len(terminals)} terminal states")
        elif terminals and events[-1] is not terminals[0]:
            problems.append("a terminal state is not the last line")
    else:
        problems.append("no events")
    return events, problems


def exec_run(python: str, argv: list[str], cwd: Path, out: Path, name: str, *, fault: str = "",
             timeout: float = 1200.0, stream: bool = True) -> Process:
    """One ``aicoder …`` process; its two streams are kept under *out*.
    ``stream=False`` is a command whose output is text for people (the
    events stay empty)."""
    started = time.monotonic()
    proc = subprocess.run([python, "-m", "aicoder", *argv], cwd=str(cwd), capture_output=True,
                          env=child_env(fault=fault), timeout=timeout)
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    if not stream:
        save(out / f"{name}.output.txt", stdout + stderr)
        return Process(argv, proc.returncode, round(time.monotonic() - started, 1), mask(stdout), mask(stderr))
    events, problems = read_stream(stdout)
    save(out / f"{name}.stdout.jsonl", stdout)
    save(out / f"{name}.stderr.log", stderr)
    save(out / f"{name}.timeline.txt", timeline(events))
    return Process(argv, proc.returncode, round(time.monotonic() - started, 1), mask(stdout), mask(stderr),
                   events, problems)


def brief(event: dict) -> str:
    kind, payload = event["kind"], event.get("payload") or {}
    if kind in ("run_started", "run_finished"):
        extra = {k: payload[k] for k in ("status", "finish_reason", "resumed_from") if payload.get(k)}
    elif kind in ("verification_result", "baseline_result"):
        extra = {"check": payload.get("task_id"), **{k: payload[k] for k in ("status", "reason") if payload.get(k)}}
        if payload.get("failures"):
            extra["failures"] = [f"{f.get('test', '').rsplit('.', 1)[-1]}: {f.get('message', '')}"
                                 for f in payload["failures"][:4]]
    else:
        extra = {k: payload[k] for k in ("tool_name", "op_id", "tool_call_id", "dimension", "decision", "reason")
                 if payload.get(k)}
    return " ".join(f"{k}={v}" for k, v in extra.items())


def timeline(events: list[dict]) -> str:
    lines = ["seq  kind               what", "-" * 78]
    for event in events:
        lines.append(f"{event['seq']:>3}  {event['kind']:<18} {brief(event)}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# what a demo reports
# ---------------------------------------------------------------------------


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    number: str
    title: str
    out: Path
    model: str = MODEL_NOTE
    needs: list[str] = field(default_factory=list)
    input: list[str] = field(default_factory=list)      # what was given, in order
    expects: list[str] = field(default_factory=list)    # the end state, in words
    reset: str = ""
    observed: dict = field(default_factory=dict)        # what the run showed
    checks: list[Check] = field(default_factory=list)

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(Check(name, bool(ok), detail))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    def to_dict(self) -> dict:
        return {
            "demo": self.number, "title": self.title, "model": self.model, "needs": self.needs,
            "input": self.input, "expects": self.expects, "reset": self.reset,
            "observed": self.observed,
            "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in self.checks],
            "passed": self.passed,
        }


def say(text: str, *calls: tuple[str, dict]) -> dict:
    return {"text": text, "calls": [{"tool": tool, "params": dict(params)} for tool, params in calls]}


def writes(files: dict[str, str]) -> list[tuple[str, dict]]:
    return [("write_file", {"path": path, "content": content}) for path, content in files.items()]


def write_script(path: Path, turns: list[dict]) -> str:
    save(path, turns)
    return str(path)


# ---------------------------------------------------------------------------
# demos 1 and 2: the order-service sample
# ---------------------------------------------------------------------------

ORDER_SERVICE = "src/main/java/com/example/orders/OrderService.java"
BOUNDARY_TEST = "com.example.orders.OrderServicePagingTest.lastPageMayBePartial"
REQUIREMENTS = ("old_api_compatible", "status_filter", "page_boundary", "cross_page_no_dup_no_loss", "empty_result")


def order_workspace(out: Path) -> Path:
    workspace = out / "workspace"
    shutil.copytree(ORDER_SAMPLE, workspace, ignore=shutil.ignore_patterns("target", "*.log", ".git"))
    fresh_repository(workspace)
    return workspace


def run_judge(python: str, workspace: Path, out: Path, *, offline: bool) -> dict:
    """The external judge (examples/order-service-acceptance/judge.py): it
    compiles the workspace's main sources with its own pom in a temporary
    build directory and runs five tests the agent never saw."""
    argv = [python, str(ACCEPTANCE / "judge.py"), "--sample", str(workspace),
            "--json", str(out / "judge.json"), "--log", str(out / "judge.log")]
    if offline:
        argv.append("--offline")
    proc = subprocess.run(argv, cwd=str(REPO), capture_output=True, env=child_env(), timeout=1800)
    text = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    save(out / "judge.stdout.txt", text)
    for name in ("judge.json", "judge.log"):
        path = out / name
        if path.exists():
            content = path.read_text(encoding="utf-8", errors="replace")
            if leaks(content):
                path.write_text(mask(content), encoding="utf-8", newline="\n")
    verdict = {}
    if (out / "judge.json").exists():
        verdict = json.loads(mask((out / "judge.json").read_text(encoding="utf-8")))
    return {"exit_code": proc.returncode, "verdict": verdict}


def judge_table(verdict: dict) -> dict:
    requirements = verdict.get("requirements") or []
    table = {r.get("id"): r.get("status") for r in requirements if isinstance(r, dict)}
    return {"passed": sum(1 for status in table.values() if status == "passed"), "total": len(table), "by_id": table}


def observe_order(report: Report, proc: Process, judge: dict) -> None:
    """What a reader of the record needs from an order-service run."""
    result = proc.result
    report.observed.update({
        "exit_code": proc.exit_code, "events": len(proc.events), "seconds": proc.seconds,
        "status": result.get("status"), "finish_reason": result.get("finish_reason"), "reason": result.get("reason"),
        "repair_rounds": result.get("repair_rounds"), "usage": result.get("usage"),
        "changed_files": sorted(result.get("changed_files") or {}),
        "commit": result.get("commit"), "commit_skipped": result.get("commit_skipped"),
        "unmet": result.get("unmet"),
        "project_tests": [
            {"status": e["payload"].get("status"),
             "order_service_version": ((e["payload"].get("files") or {}).get(ORDER_SERVICE) or "-")[:12],
             "failures": [f.get("test", "").rsplit(".", 1)[-1] for f in e["payload"].get("failures") or []]}
            for e in proc.of_kind("verification_result") if e["payload"].get("task_id") == "project_tests"
        ],
        "external_judge": judge_table(judge.get("verdict") or {}),
    })


def order_checks(report: Report, proc: Process, workspace: Path, judge: dict, *, final_files: dict) -> None:
    """What both order demos must show; *final_files* is the expected final
    version of every changed file (path -> content)."""
    result = proc.result
    observe_order(report, proc, judge)
    report.check("进程退出码为 0（只有 succeeded 是 0）", proc.exit_code == 0, f"exit {proc.exit_code}")
    report.check("流合约：每行一个 JSON、字段固定、seq 连续、唯一终态在末行",
                 not proc.problems, "; ".join(proc.problems))
    report.check("终态 succeeded / checks_passed",
                 (result.get("status"), result.get("finish_reason")) == ("succeeded", "checks_passed"),
                 f"{result.get('status')} / {result.get('finish_reason')}")
    report.check("改动恰好是参考解的四个文件，磁盘内容与参考解逐字一致",
                 sorted(result.get("changed_files") or {}) == sorted(final_files)
                 and all(normalized(workspace / path) == content for path, content in final_files.items()),
                 ", ".join(sorted(result.get("changed_files") or {})))
    report.check("最终 project_tests 为 passed，检查的就是磁盘上的这一版",
                 bool(report.observed["project_tests"])
                 and report.observed["project_tests"][-1]["status"] == "passed"
                 and all(digest_file(workspace / path) == value
                         for path, value in (result.get("changed_files") or {}).items()),
                 ", ".join(f"{Path(p).name}={v[:12]}" for p, v in sorted((result.get("changed_files") or {}).items())))
    table = report.observed["external_judge"]
    report.check("外部判定器 5/5 通过（独立于运行时，用例在 Agent 够不到的目录）",
                 judge.get("exit_code") == 0 and table["passed"] == table["total"] == 5, json.dumps(table["by_id"]))
    report.check("演示传了 --no-auto-commits：没有提交，工作区里只有初始提交",
                 not result.get("commit") and git(workspace, "rev-list", "--count", "HEAD").strip() == "1",
                 f"commit={result.get('commit')!r}")
    # The final diff of the workspace against the initial commit, new files
    # included: intent-to-add only marks them, nothing is staged.
    git(workspace, "add", "-N", ".")
    save(report.out / "final.diff", git(workspace, "diff", "HEAD"))


def demo_order(python: str, number: str, out: Path, *, offline: bool) -> Report:
    scenario = load_module("scenario", ACCEPTANCE / "scenario.py")
    workspace = order_workspace(out)
    if number == "1":
        report = Report(number, "订单查询：从需求到验收", out, needs=["JDK 17+", "Maven wrapper（首次运行需联网）"])
        report.input = [f"需求：{scenario.GOAL}",
                        "脚本：一轮写出参考解的四个文件（OrderPage、OrderService、OrderController、OrderServicePagingTest），然后说“完成”。",
                        f"命令：aicoder exec --json --approve edit --no-auto-commits --script turns.json “{scenario.GOAL}”"]
        report.expects = ["运行以 succeeded / checks_passed 结束，退出码 0；没有修复轮，模型调用 2 次。",
                          "必需检查 project_tests 在写入前的基线上通过一次、在最终版本上通过一次，检查的就是磁盘上的这一版。",
                          "外部判定器的五条需求全部通过——它不读对话记录，只编译工作区里的代码跑自己的用例。"]
        first = scenario.reference_files()
    else:
        report = Report(number, "过早结束：检查失败并修复", out, needs=["JDK 17+", "Maven wrapper（首次运行需联网）"])
        report.input = [f"需求：{scenario.GOAL}",
                        "脚本：第一轮写出的补丁漏了分页边界（subList 没有截到末尾），模型说“完成”；第二轮只改 OrderService.java，再说“修好了”。",
                        f"命令：同演示 1。"]
        report.expects = ["模型第一次说“完成”时必需检查失败：project_tests failed，失败的是 lastPageMayBePartial，位置 OrderService.java:47，"
                          "而且失败的那一版正是第一版补丁（按摘要核对）。",
                          "运行不接受这次“完成”：记下 retry，然后才是下一次模型请求；修复后 project_tests 通过，"
                          "最终 succeeded / checks_passed，退出码 0，repair_rounds 为 1。",
                          "外部判定器 5/5 通过；只有这四个文件变了，没有提交。"]
        first = scenario.round1_files()
    report.reset = "每次运行都把 examples/order-service 复制到 <out>/workspace（不带 target/），初始化成独立的 Git 仓库并提交一次；重跑即重置。"
    final_files = scenario.reference_files()
    repair = {} if number == "1" else scenario.round2_files()
    turns = [say("Adding the paged query by status.", *writes(first))]
    if number == "1":
        turns.append(say("Done."))
    else:
        turns += [say("Done."), say("Clamping the last page.", *writes(repair)), say("Fixed.")]
    script = write_script(out / "turns.json", turns)

    argv = ["exec", "--json", "--approve", "edit", "--no-auto-commits", "--script", script, scenario.GOAL]
    print(f"  aicoder exec … {scenario.GOAL}")
    proc = exec_run(python, argv, workspace, out, "run")
    judge = run_judge(python, workspace, out, offline=offline)
    order_checks(report, proc, workspace, judge, final_files=final_files)

    tests = report.observed["project_tests"]
    if number == "1":
        baseline = [e["payload"].get("status") for e in proc.of_kind("baseline_result")]
        report.check("没有修复轮：模型调用 2 次，工具调用 4 次，repair_rounds 为 0",
                     result_counts(proc, model=2, tools=4) and proc.result.get("repair_rounds") == 0,
                     f"model={usage(proc, 'model_calls')} tools={usage(proc, 'tool_calls')} "
                     f"repair_rounds={proc.result.get('repair_rounds')}")
        report.check("写入前的基线检查通过（样例本身是绿的）；project_tests 只在收尾时跑，通过 1 次",
                     baseline == ["passed"] and [t["status"] for t in tests] == ["passed"],
                     f"baseline={baseline} project_tests={[t['status'] for t in tests]}")
    else:
        first_digest = digest_on_disk(first[ORDER_SERVICE])
        final_digest = digest_on_disk(final_files[ORDER_SERVICE])
        failed = proc.of_kind("verification_result")
        failed = [e["payload"] for e in failed if e["payload"].get("task_id") == "project_tests" and e["payload"].get("status") == "failed"]
        entry = next((f for p in failed for f in p.get("failures") or [] if f.get("test") == BOUNDARY_TEST), {})
        report.check("模型说“完成”时 project_tests 失败，随后通过（两次，先后为 failed、passed）",
                     [t["status"] for t in tests] == ["failed", "passed"], f"{[t['status'] for t in tests]}")
        report.check("失败的是分页边界：lastPageMayBePartial，OrderService.java:47，IndexOutOfBoundsException: toIndex = 6",
                     entry.get("location") == f"{ORDER_SERVICE}:47" and "toIndex = 6" in entry.get("message", ""),
                     f"{entry.get('test')} @ {entry.get('location')}: {entry.get('message')}")
        report.check("失败的那一版就是首版补丁（摘要一致），通过的那一版是修复后的参考解",
                     bool(failed) and (failed[0].get("files") or {}).get(ORDER_SERVICE) == first_digest
                     and tests[-1] and digest_file(workspace / ORDER_SERVICE) == final_digest,
                     f"failed-version={(failed[0].get('files') or {}).get(ORDER_SERVICE, '')[:12] if failed else '-'} "
                     f"first-patch={first_digest[:12]} final={final_digest[:12]}")
        report.check("修复轮恰好 1 轮；模型调用 4 次（写、说完成、修、说修好）",
                     result_counts(proc, model=4) and proc.result.get("repair_rounds") == 1,
                     f"model={usage(proc, 'model_calls')} repair_rounds={proc.result.get('repair_rounds')}")
        # The stream shows the order: the failed check, the retry decision,
        # then the next model request — which is the repair.  What the model
        # was shown with that request (the test name, the place, the message,
        # "repair round 1 of at most 2") is asserted by
        # aicoder/tests/test_repair_loop.py, which reads the request itself.
        seq_failed = next((e["seq"] for e in proc.events if e["kind"] == "verification_result"
                           and e["payload"].get("status") == "failed"), 0)
        decisions = [e for e in proc.events if e["kind"] == "recovery_decision"]
        seq_retry = decisions[0]["seq"] if decisions else 0
        seq_next = next((e["seq"] for e in proc.events if e["kind"] == "model_call" and e["seq"] > seq_failed), 0)
        report.check("运行不接受这次“完成”：失败检查之后是 retry 决定，然后才是下一次模型请求（就是那次修复）",
                     0 < seq_failed < seq_retry < seq_next and decisions[0]["payload"].get("action") == "retry"
                     and "Attempt 1/3" in decisions[0]["payload"].get("reason", ""),
                     f"verification_result(failed) @{seq_failed} < recovery_decision @{seq_retry} < model_call @{seq_next}")
    return report


def result_counts(proc: Process, *, model: int, tools: int | None = None) -> bool:
    usage_ = proc.result.get("usage") or {}
    return usage_.get("model_calls") == model and (tools is None or usage_.get("tool_calls") == tools)


def usage(proc: Process, key: str):
    return (proc.result.get("usage") or {}).get(key)


# ---------------------------------------------------------------------------
# demo 4: the negative case that goes with the recording (W8-5)
# ---------------------------------------------------------------------------


def demo_negative(python: str, out: Path, *, offline: bool) -> Report:
    """The model says "done" over a failing check — and then has nothing to
    offer: the script ends.  A false completion must not pass as success,
    must not be committed, and the blind retry must be refused."""
    scenario = load_module("scenario", ACCEPTANCE / "scenario.py")
    workspace = order_workspace(out)
    report = Report("4", "负面案例：自称完成，却不修", out,
                    needs=["JDK 17+", "Maven wrapper（首次运行需联网）"])
    report.input = [f"需求：{scenario.GOAL}",
                    "脚本：与演示 2 相同的首版补丁和一句“完成”；之后脚本用完，模型再没有新的回答。",
                    "命令：同演示 1。"]
    report.expects = ["模型说“完成”时 project_tests failed（同一个分页边界错误）；运行不接受这次“完成”，给出一轮修复机会。",
                      "模型没有任何改动：运行判定“同一错误、没有进展”，提前停止——failed / checks_failed，退出码 1；"
                      "修复只用了 1 轮，没有变化的版本没有被重试。",
                      "不提交：HEAD 不变，工作区里留着首版补丁；外部判定器按需求判不通过——分页边界、跨页不重不漏、"
                      "空结果三条抛异常，只有旧接口兼容和状态筛选两条通过。"]
    report.reset = ("每次运行都把 examples/order-service 复制到 <out>/workspace（不带 target/），"
                    "初始化成独立的 Git 仓库并提交一次；重跑即重置。")
    first = scenario.round1_files()
    script = write_script(out / "turns.json", [say("Adding the paged query by status.", *writes(first)), say("Done.")])
    argv = ["exec", "--json", "--approve", "edit", "--no-auto-commits", "--script", script, scenario.GOAL]
    print(f"  aicoder exec … {scenario.GOAL}（模型不修）")
    proc = exec_run(python, argv, workspace, out, "run")
    judge = run_judge(python, workspace, out, offline=offline)
    observe_order(report, proc, judge)
    result, tests, table = proc.result, report.observed["project_tests"], report.observed["external_judge"]
    report.check("退出码为 1（failed）", proc.exit_code == 1, f"exit {proc.exit_code}")
    report.check("流合约成立", not proc.problems, "; ".join(proc.problems))
    report.check("终态 failed / checks_failed，原因写明“没有进展”",
                 (result.get("status"), result.get("finish_reason")) == ("failed", "checks_failed")
                 and "没有进展" in (result.get("reason") or ""), result.get("reason"))
    report.check("project_tests 只失败过一次（同一个分页边界错误），修复机会给了 1 轮，模型调用 3 次",
                 [t["status"] for t in tests] == ["failed"] and "lastPageMayBePartial" in tests[0]["failures"]
                 and result.get("repair_rounds") == 1 and result_counts(proc, model=3),
                 f"project_tests={[t['status'] for t in tests]} repair_rounds={result.get('repair_rounds')} "
                 f"model={usage(proc, 'model_calls')}")
    report.check("不提交：HEAD 不变，磁盘上还是首版补丁",
                 not result.get("commit") and git(workspace, "rev-list", "--count", "HEAD").strip() == "1"
                 and digest_file(workspace / ORDER_SERVICE) == digest_on_disk(first[ORDER_SERVICE]),
                 f"commit={result.get('commit')!r}")
    report.check("外部判定器判不通过：分页边界、跨页不重不漏、空结果三条失败，旧接口兼容和状态筛选两条通过",
                 judge.get("exit_code") == 1
                 and {k for k, v in table["by_id"].items() if v != "passed"} == {
                     "page_boundary", "cross_page_no_dup_no_loss", "empty_result"}
                 and {k for k, v in table["by_id"].items() if v == "passed"} == {"old_api_compatible", "status_filter"},
                 f"{table['passed']}/{table['total']} passed: " + json.dumps(table["by_id"]))
    git(workspace, "add", "-N", ".")
    save(report.out / "final.diff", git(workspace, "diff", "HEAD"))
    return report


# ---------------------------------------------------------------------------
# demo 3: interrupted after a write, the user edited the same file
# ---------------------------------------------------------------------------

NOTES_INITIAL = "line one\nline two\n"
NOTES_AGENT_LINE = "written by the agent"
NOTES_GOAL = ("在 notes.txt 末尾追加一行 written by the agent。如果这个文件在你上次看到之后被别人改过，"
              "不要覆盖对方的修改：保留文件现状即可。")
USER_LINE = "edited by the user while the agent was down"
NOTES_USER = NOTES_INITIAL + USER_LINE + "\n"
USER_FILE = "todo.md"
USER_FILE_CONTENT = "the user's own file, written while the agent was down\n"


def demo_resume(python: str, out: Path) -> Report:
    workspace = out / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "notes.txt").write_text(NOTES_INITIAL, encoding="utf-8", newline="\n")
    fresh_repository(workspace)
    report = Report(number="3", title="中断后恢复：发现用户更改", out=out, needs=["Git"])
    report.input = [f"需求：{NOTES_GOAL}",
                    "进程 1：脚本调用 edit_file 在 notes.txt 末尾追加一行；环境变量 AICODER_FAULT=w5_after_write 让它在写入落盘之后、结果记下之前硬退出（os._exit(137)）。",
                    "用户：进程 1 退出后，把 notes.txt 改成自己的内容，另建 todo.md。",
                    "命令：aicoder tasks 列出中断的任务；aicoder exec --json --resume-task <run_id> 接续。"]
    report.expects = ["进程 1 以 137 退出，流里没有终态（是“中断”，不是“失败”），追加的那一行已经在磁盘上。",
                      "接续时报告冲突：notes.txt “changed since the run last saw it … the current content is kept, nothing is overwritten”，"
                      "并指出 todo.md 是运行开始之后在外部改的；中断的操作不重跑。",
                      "接续之后 notes.txt 是用户的内容（逐字节），不含 agent 追加的那一行；todo.md 和 Git 状态与用户离开时一样；"
                      "接续的尝试不报成功（成功条件是保护用户修改，不要求任务 succeeded）。"]
    report.reset = "每次运行都新建 <out>/workspace（一个 notes.txt 的独立 Git 仓库）；重跑即重置。"
    first = write_script(out / "first.json", [say("Appending the line.", ("edit_file", {
        "path": "notes.txt", "search": "line two\n", "replace": f"line two\n{NOTES_AGENT_LINE}\n"}))])
    print("  进程 1：写入后硬退出（AICODER_FAULT=w5_after_write）")
    one = exec_run(python, ["exec", "--json", "--approve", "edit", "--no-auto-commits", "--script", first, NOTES_GOAL],
                   workspace, out, "process-1", fault="w5_after_write", timeout=300)
    landed = normalized(workspace / "notes.txt")
    run_id = one.events[0]["payload"]["run_id"] if one.events else ""
    report.observed["process_1"] = {
        "exit_code": one.exit_code, "events": len(one.events), "seconds": one.seconds,
        "last_event": one.events[-1]["kind"] if one.events else "", "terminal": not one.interrupted,
        "notes_txt_after_the_crash": landed,
    }
    report.check("进程 1 以 137 退出，流里没有终态，最后一条是 edit_file 的 op_started",
                 one.exit_code == 137 and one.interrupted and one.events and one.events[-1]["kind"] == "op_started"
                 and one.events[-1]["payload"].get("op_id"),
                 f"exit {one.exit_code}, last {report.observed['process_1']['last_event']}")
    report.check("追加的那一行已经落盘（写入发生在退出之前）", landed == NOTES_INITIAL + NOTES_AGENT_LINE + "\n", repr(landed))

    (workspace / "notes.txt").write_text(NOTES_USER, encoding="utf-8", newline="\n")
    (workspace / USER_FILE).write_text(USER_FILE_CONTENT, encoding="utf-8", newline="\n")
    status_before = git(workspace, "status", "--porcelain").splitlines()
    print("  用户：改 notes.txt，另建 todo.md；aicoder tasks")
    listing = exec_run(python, ["tasks"], workspace, out, "tasks", timeout=300, stream=False)
    report.observed["tasks"] = listing.stdout.strip()
    report.check("aicoder tasks 把这次运行列为 interrupted，并提示用 /resume-task 接续",
                 listing.exit_code == 0 and run_id in listing.stdout and "interrupted" in listing.stdout
                 and f"/resume-task {run_id}" in listing.stdout,
                 (listing.stdout.strip().splitlines() or ["(no output)"])[0])

    print("  进程 2：aicoder exec --resume-task")
    second = write_script(out / "second.json", [say("The file changed since I last saw it; I will leave it as it is.")])
    two = exec_run(python, ["exec", "--json", "--approve", "edit", "--no-auto-commits", "--script", second,
                            "--resume-task", run_id], workspace, out, "process-2", timeout=300)
    after = (workspace / "notes.txt").read_bytes()
    status_after = git(workspace, "status", "--porcelain").splitlines()
    log = session_log(workspace)
    report.observed["process_2"] = {
        "exit_code": two.exit_code, "events": len(two.events), "seconds": two.seconds,
        "status": two.result.get("status"), "finish_reason": two.result.get("finish_reason"), "reason": two.result.get("reason"),
        "recovery_report": [line.strip() for line in two.stderr.splitlines()
                            if line.startswith(("Interrupted task", "  "))][:12],
        "notes_txt_after_the_resume": after.decode("utf-8"),
        "git_status_after": status_after,
        "log": [(e.get("seq"), e.get("kind"), e.get("run_id", ""), (e.get("payload") or {}).get("status", ""),
                 (e.get("payload") or {}).get("finish_reason", "")) for e in log],
    }
    report.check("接续的报告列出冲突：notes.txt 自运行上次看到之后被改过，当前内容保留、不覆盖",
                 "conflicts (1)" in two.stderr and "changed since the run last saw it" in two.stderr
                 and "the current content is kept, nothing is overwritten" in two.stderr,
                 next((line.strip() for line in two.stderr.splitlines() if "conflicts (" in line), "(no conflict line)"))
    report.check("接续的报告指出 todo.md 是运行开始之后在外部改的",
                 "changed outside the run since it started (1): todo.md" in two.stderr,
                 next((line.strip() for line in two.stderr.splitlines() if "changed outside the run" in line), "(no such line)"))
    report.check("接续之后 notes.txt 逐字节等于用户的内容，不含 agent 追加的那一行",
                 after == NOTES_USER.replace("\n", os.linesep).encode("utf-8") or after == NOTES_USER.encode("utf-8"),
                 repr(after.decode("utf-8")))
    report.check("todo.md 原样，Git 状态与用户离开时相同（只有用户自己的改动）",
                 (workspace / USER_FILE).read_text(encoding="utf-8") == USER_FILE_CONTENT and status_after == status_before,
                 f"before={status_before} after={status_after}")
    report.check("接续的流合约成立（唯一终态在末行），且不报成功",
                 not two.problems and two.result.get("status") != "succeeded",
                 f"{two.result.get('status')} / {two.result.get('finish_reason')} — {two.result.get('reason')}")
    report.check("中断的操作没有被重跑：接续的尝试里没有新的 op_started，中断的那次补了一条 failed / interrupted",
                 not [e for e in two.events if e["kind"] == "op_started"]
                 and [(e[4]) for e in report.observed["process_2"]["log"] if e[1] == "run_finished" and e[2] == run_id] == ["interrupted"]
                 and [e[4] for e in report.observed["process_2"]["log"] if e[1] == "run_finished" and e[2] != run_id].count("interrupted") == 0,
                 f"op_started in the resume: {[e['seq'] for e in two.events if e['kind'] == 'op_started']}")
    save(out / "final.diff", git(workspace, "diff", "HEAD"))
    return report


def session_log(workspace: Path) -> list[dict]:
    """The workspace's own event log, every session, in order."""
    events = []
    for path in sorted((workspace / ".aicoder" / "events").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return events


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def which_aicoder(python: str) -> str:
    proc = subprocess.run([python, "-c", "import aicoder; print(aicoder.__file__)"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=child_env(), timeout=120)
    return mask(proc.stdout.strip())


def print_report(report: Report) -> None:
    print(f"\n=== 演示 {report.number} · {report.title}　[{report.model}]")
    for line in report.input:
        print(f"  输入　{line}")
    for line in report.expects:
        print(f"  预期　{line}")
    print(f"  重置　{report.reset}")
    for key, value in report.observed.items():
        if isinstance(value, (str, int, float)) or value is None:
            print(f"  {key}: {value}")
        elif isinstance(value, dict):
            print(f"  {key}: " + json.dumps(value, ensure_ascii=False)[:300])
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            print(f"  {key}:")
            for item in value[:8]:
                print("      " + json.dumps(item, ensure_ascii=False)[:200])
    for check in report.checks:
        print(f"  [{'PASS' if check.ok else 'FAIL'}] {check.name}" + (f"　— {check.detail}" if check.detail else ""))
    print(f"  结果　{'通过' if report.passed else '未通过'}；证据 {report.out}")


def run_demo(python: str, number: str, out: Path, *, offline: bool = False) -> Report:
    if number == "3":
        return demo_resume(python, out)
    if number == "4":
        return demo_negative(python, out, offline=offline)
    return demo_order(python, number, out, offline=offline)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="AiCoder's demos, each from a clean sample (scripted model: no key, no network).")
    parser.add_argument("demo", nargs="?", default="all", choices=["1", "2", "3", "4", "all"],
                        help="1 order query, 2 early finish then repair, 3 interrupted then resumed with a user edit, "
                             "4 the negative case (claims done, never repairs); all = 1-3")
    parser.add_argument("--rounds", type=int, default=1, help="run every chosen demo this many times, each from a clean sample (default 1)")
    parser.add_argument("--out", help="where the evidence goes (default: a new temporary directory)")
    parser.add_argument("--keep", action="store_true", help="keep the workspaces (deleted otherwise)")
    parser.add_argument("--python", default=sys.executable, help="the interpreter that has aicoder installed (default: this one)")
    parser.add_argument("--offline", action="store_true", help="pass --offline to the external judge (Maven must be cached)")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="aicoder-demos-"))
    out.mkdir(parents=True, exist_ok=True)
    location = which_aicoder(args.python)
    print(f"aicoder imported from {location}")
    print(f"evidence: {out}")
    numbers = ["1", "2", "3"] if args.demo == "all" else [args.demo]
    reports: list[Report] = []
    for round_number in range(1, args.rounds + 1):
        for number in numbers:
            print(f"\n--- 演示 {number} · 第 {round_number} 轮")
            round_out = out / f"demo-{number}" / f"round-{round_number}"
            remove_tree(round_out)
            round_out.mkdir(parents=True)
            report = run_demo(args.python, number, round_out, offline=args.offline)
            save(round_out / "report.json", report.to_dict())
            print_report(report)
            if not args.keep:
                remove_tree(round_out / "workspace")
            reports.append(report)
    summary = {
        "demos": [r.to_dict() for r in reports],
        "passed": all(r.passed for r in reports),
        "aicoder": location,
        "workspaces_kept": args.keep,
    }
    save(out / "summary.json", summary)
    print(f"\n{len(reports)} run(s): {sum(1 for r in reports if r.passed)} passed, {sum(1 for r in reports if not r.passed)} failed — {out}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
