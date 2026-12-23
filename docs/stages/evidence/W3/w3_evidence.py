"""W3 evidence generator — the acceptance cases W3-1 … W3-5, on the real toolchains.

Regenerates everything under ``cases/`` and ``judge/`` from real runs: the
real ``tsc`` on aicoder-tui, a real ``py_compile``, the real Maven wrapper
on the order-service sample, the external judge, and the real runtime with
only the model scripted (both runners).  Run from the repo root, after
``npm --prefix aicoder-tui ci``, with a JDK installed:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W3\\w3_evidence.py

Do not run it while the test suite is running: W3-1 puts probe files into
this repository's source directories for a few seconds.

Private paths are masked in every artifact (<repo>, <home>, <tmp>, <python>,
<user>, <jdk>, <node>).
"""
from __future__ import annotations

import difflib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.getcwd())

from aicoder.tests import run_harness as h  # noqa: E402
from aicoder.tests import test_project_verification as pv  # noqa: E402
from aicoder.tests import test_repair_loop as rl  # noqa: E402
from aicoder.tests.w3_harness import ACCEPTANCE, REPO, acceptance_module  # noqa: E402
from aicoder.verification.planner import plan_verification_tasks  # noqa: E402
from aicoder.verification.project import TSC  # noqa: E402
from aicoder.verification.runner import run_verification_tasks  # noqa: E402

OUT = Path("docs/stages/evidence/W3")
scenario = acceptance_module("scenario")
judge = acceptance_module("judge")


# ---------------------------------------------------------------------------
# masking
# ---------------------------------------------------------------------------


def private_pairs() -> list[tuple[str, str]]:
    """(private string, token), longest first: the temp directory is inside
    the home directory and must be replaced before it."""
    home = str(Path.home())
    pairs = [
        (sys.executable, "<python>"),
        (os.getcwd(), "<repo>"),
        (home, "<home>"),
        (tempfile.gettempdir(), "<tmp>"),
        (os.environ.get("JAVA_HOME", ""), "<jdk>"),
        (str(Path(shutil.which("node") or "x").parent), "<node-dir>"),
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
    path = OUT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
    text = mask(content)
    leaks = [raw for raw, _ in private_pairs() if raw in text]
    assert not leaks, f"evidence would leak private paths: {leaks!r}"
    path.write_text(text, encoding="utf-8", newline="\n")


def logged_judge(sample: Path, stem: str) -> dict:
    """The external judge on *sample*, its Maven output kept under judge/."""
    log_path = OUT / "judge" / f"{stem}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8", newline="\n") as log:
        result = judge.judge(sample, log=log)
    save(f"judge/{stem}.log", log_path.read_text(encoding="utf-8"))
    return clean(result)


def outcome(result) -> dict:
    """The part of a RunResult a reader of the record needs."""
    return clean({
        "status": result.status,
        "finish_reason": result.finish_reason,
        "reason": result.reason,
        "final_response": result.final_response,
        "changed_files": result.changed_files,
        "checks": result.checks,
        "unmet": result.unmet,
        "repair_rounds": result.repair_rounds,
        "preexisting_failures": result.preexisting_failures,
        "model_calls": result.usage.model_calls,
        "tool_calls": result.usage.tool_calls,
        "commit": result.commit,
        "duration_ms": result.duration_ms,
    })


def verification_events(coder, task_id: str | None = None) -> list[dict]:
    kinds = ("verification_started", "verification_result", "baseline_result",
             "verification_suppressed", "verification_finished")
    out = []
    for e in h.events(coder.root, coder.session_id):
        if e["kind"] not in kinds:
            continue
        if task_id and e["kind"] == "verification_result" and e["payload"].get("task_id") != task_id:
            continue
        payload = dict(e["payload"])
        payload.pop("argv", None)     # machine paths; the plan is in cases/*.json
        out.append(clean({"iteration": e["iteration"], "kind": e["kind"], "payload": payload}))
    return out


def check_logs(root: Path, task_id: str) -> list[tuple[str, str]]:
    """The check logs of the run, oldest first."""
    directory = Path(root, ".aicoder", "checks", "logs")
    return [
        (path.name, path.read_text(encoding="utf-8", errors="replace"))
        for path in sorted(directory.glob(f"*-{task_id}-*.log"))
    ]


ROUND_NAMES = ("baseline", "round1", "round2", "round3")


def last_user_text(messages: list[dict]) -> str:
    return next(m["content"] for m in reversed(messages) if m.get("role") == "user")


# ---------------------------------------------------------------------------
# environment
# ---------------------------------------------------------------------------


def tool_version(argv: list[str]) -> str:
    """First line of a tool's version output; ``npm`` and ``mvn`` are ``.cmd``
    files on Windows, so the name is resolved first (no shell)."""
    try:
        argv = [shutil.which(argv[0]) or argv[0], *argv[1:]]
        proc = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        return mask((proc.stdout + proc.stderr).strip().splitlines()[0])
    except (OSError, IndexError, subprocess.SubprocessError):
        return "not found"


def environment() -> None:
    save("environment.json", {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "node": tool_version(["node", "--version"]),
        "npm": tool_version(["npm", "--version"]),
        "java": tool_version(["java", "-version"]),
        "maven": tool_version(["mvn", "-version"]),
        "maven_wrapper": (ACCEPTANCE.parent / "order-service" / ".mvn" / "wrapper"
                          / "maven-wrapper.properties").read_text(encoding="utf-8").strip().splitlines()[-1],
        "spring_boot": "3.5.16 (spring-boot-starter-parent)",
        "git": tool_version(["git", "--version"]),
        "head": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                encoding="utf-8").stdout.strip(),
    })


# ---------------------------------------------------------------------------
# W3-1  Python at the root, one typecheck in aicoder-tui, independent results
# ---------------------------------------------------------------------------


def w3_1() -> None:
    assert (REPO / "aicoder-tui" / TSC).is_file(), "run npm --prefix aicoder-tui ci first"
    made = [pv.touch(REPO, rel, content) for rel, content in (
        (pv.PROBES[0], "x = (1, 2)\n"),
        (pv.PROBES[1], "export const fine: number = 1;\n"),
        (pv.PROBES[2], "export const ok: number = 2;\n"),
    )]
    try:
        tasks = [t for t in plan_verification_tasks(
            list(pv.PROBES), root=str(REPO), file_versions=pv.versions_of(REPO, list(pv.PROBES)),
            stage="final",
        ) if t.required]

        def run(broken: str) -> dict:
            (REPO / pv.PROBES[0]).write_text(
                "x = (1, 2\n" if broken == "python" else "x = (1, 2)\n", encoding="utf-8")
            (REPO / pv.PROBES[1]).write_text(
                "export const broken: number = 'not a number';\n" if broken == "ts"
                else "export const fine: number = 1;\n", encoding="utf-8")
            import dataclasses
            fresh = pv.versions_of(REPO, list(pv.PROBES))
            # each task keeps the binding the planner gave it, at the new version
            rebound = [dataclasses.replace(t, files={f: fresh[f] for f in t.files}) for t in tasks]
            cwds: list[str] = []
            real_run = subprocess.run

            def counting(args, *rest, **kwargs):
                if TSC in args:
                    cwds.append(kwargs["cwd"])
                return real_run(args, *rest, **kwargs)

            from unittest.mock import patch
            with patch("aicoder.verification.runner.subprocess.run", side_effect=counting):
                results = run_verification_tasks(rebound, root=str(REPO)).results
            return clean({
                "broken_side": broken,
                "tsc_cwd": cwds,
                "results": [{
                    "task_id": r.task_id, "status": r.status, "exit_code": r.exit_code,
                    "cwd": r.cwd, "project": r.project, "files": r.files,
                    "failures": r.failures, "output_preview": r.output_preview,
                    "duration_ms": r.duration_ms,
                } for r in results],
            })

        ts_broken, python_broken = run("ts"), run("python")
    finally:
        for probe in made:
            probe.unlink(missing_ok=True)

    save("cases/W3-1.json", {
        "changed": list(pv.PROBES),
        "plan": [{"task_id": t.task_id, "cwd": t.cwd, "argv": t.argv, "files": t.files, "required": t.required}
                 for t in tasks],
        "runs": [ts_broken, python_broken],
        "note": "Each run: one py_compile at the repository root and ONE tsc in aicoder-tui/ "
                "for both the .tsx and the .ts; whichever side is broken is the only result that fails.",
    })


# ---------------------------------------------------------------------------
# W3-2  the same external tests on the original sample and on the reference
# ---------------------------------------------------------------------------


def w3_2(tmp: Path) -> None:
    original = scenario.fresh_sample(tmp / "w3-2-original")
    reference = scenario.fresh_sample(tmp / "w3-2-reference")
    before = logged_judge(original, "W3-2-original")
    scenario.apply_reference(reference)
    after = logged_judge(reference, "W3-2-reference")

    patch_text = ""
    for rel in scenario.reference_files():
        old = (original / rel).read_text(encoding="utf-8").splitlines(keepends=True) \
            if (original / rel).exists() else []
        new = (reference / rel).read_text(encoding="utf-8").splitlines(keepends=True)
        patch_text += "".join(difflib.unified_diff(old, new, fromfile=f"a/{rel}", tofile=f"b/{rel}"))
    save("judge/reference.patch", patch_text)

    own = {}
    for name, sample in (("original", original), ("reference", reference)):
        # the project's OWN suite is recorded too: it is green on both, which
        # is what makes the external judge the only thing that can tell them apart
        argv = judge.maven_command(sample) + ["-B", "test"]
        proc = subprocess.run(argv, cwd=str(sample), env=judge.maven_env(), capture_output=True, timeout=900)
        text = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
        own[name] = {
            "exit_code": proc.returncode,
            "summary": [line.strip() for line in text.replace("\r\n", "\n").splitlines()
                        if "Tests run:" in line and " -- in " not in line],
        }
        save(f"judge/W3-2-{name}-own-tests.log", text)

    save("cases/W3-2.json", {
        "original_sample": {"own_tests": own["original"], "external_judge": before},
        "reference_solution": {"own_tests": own["reference"], "external_judge": after},
        "requirements": judge.REQUIREMENTS,
        "note": "The judge compiles the sample's src/main/java with its own pom in a temporary "
                "build directory and reads only test cases; the sample directory is never written.",
    })


# ---------------------------------------------------------------------------
# W3-3  first patch misses the page boundary — both runners
# ---------------------------------------------------------------------------


def w3_3(tmp: Path, runner: str) -> None:
    root = rl.sample_workspace(tmp / f"w3-3-{runner}")
    steps = [("Adding paged query by status.", scenario.round1_files()), "Done.",
             ("Clamping the last page.", scenario.round2_files()), "Fixed."]
    monkeypatch = pytest.MonkeyPatch()
    try:
        run = rl.run_sample(root, monkeypatch, rl.cot_script(steps), rl.fc_script(steps), runner)
    finally:
        monkeypatch.undo()
    result, coder = run.result, run.coder
    logs = check_logs(root, "project_tests")

    final = logged_judge(root, f"W3-3-{runner}-final")
    for index, diff in enumerate(run.diffs, start=1):
        save(f"cases/W3-3-{runner}.round{index}.diff", diff)
    for round_name, (_, text) in zip(ROUND_NAMES, logs):
        save(f"judge/W3-3-{runner}.maven.{round_name}.log", text)

    save(f"cases/W3-3-{runner}.json", {
        "runner": runner,
        "script": [step if isinstance(step, str) else step[0] for step in steps],
        "outcome": outcome(result),
        "baseline": [e for e in verification_events(coder) if e["kind"] == "baseline_result"],
        "project_tests": verification_events(coder, "project_tests"),
        "shown_to_the_model_when_it_claimed_done": mask(last_user_text(run.requests[2])),
        "maven_runs": len(run.mvn_runs),
        "diffs": [f"cases/W3-3-{runner}.round{i}.diff" for i in (1, 2)],
        "external_judge_after_the_run": final,
    })


# ---------------------------------------------------------------------------
# W3-4  the model keeps submitting wrong answers
# ---------------------------------------------------------------------------


def w3_4(tmp: Path) -> None:
    # (a) hermetic, real pytest: three wrong answers in a row
    project = tmp / "w3-4-pytest"
    project.mkdir()
    rl.python_project(project)
    h.init_git(project)
    base = h.head(project)
    coder = h.make_coder(
        project,
        ["One.\n" + h.write("calc.py", "def add(a, b):\n    return a - b\n"),
         "Two.\n" + h.write("calc.py", "def add(a, b):\n    return a * b\n"),
         "Three.\n" + h.write("calc.py", "def add(a, b):\n    return a / b\n"),
         "Done."],
        confirm=[True, True, True], approval=h.ALL_COMMANDS, git=True, auto_commits=True,
    )
    with rl.ProcessSpy("pytest") as spy:
        three = h.run(coder, "break calc.py", required_checks=rl.PYTEST_REQUIRED)
    save("cases/W3-4.json", {
        "three_wrong_answers_pytest": {
            "outcome": outcome(three), "pytest_runs": len(spy.calls),
            "head_unchanged": h.head(project) == base,
            "test_subset_results": [
                {"status": e["payload"]["status"], "failures": [f["test"] for f in e["payload"]["failures"]]}
                for e in h.events(project, coder.session_id)
                if e["kind"] == "verification_result" and e["payload"]["task_id"] == "test_subset"
            ],
        },
    })

    # (b) real Maven: the same failure again with nothing changed
    root = rl.sample_workspace(tmp / "w3-4-maven")
    first_commit = h.head(root)
    steps = [("Adding paged query by status.", scenario.round1_files()), "Done.", "done."]
    run = rl.run_sample(root, pytest.MonkeyPatch(), rl.cot_script(steps), rl.fc_script(steps), "cot")
    payload = json.loads((OUT / "cases/W3-4.json").read_text(encoding="utf-8"))
    payload["same_failure_unchanged_maven"] = {
        "outcome": outcome(run.result),
        "maven_runs": len(run.mvn_runs),
        "head_unchanged": h.head(root) == first_commit,
        "stop_reason": run.result.reason,
    }
    save("cases/W3-4.json", payload)


# ---------------------------------------------------------------------------
# W3-5  an unrelated failure preset, then Maven goes missing
# ---------------------------------------------------------------------------


def w3_5(tmp: Path) -> None:
    from aicoder.verification import planner, project

    root = rl.sample_workspace(tmp / "w3-5")
    scenario.write_files(root, scenario.unrelated_failure_files())     # preset, unrelated
    real_command, real_which = project.maven_command, shutil.which
    planned: list[int] = []

    def maven_disappears(project_root):
        planned.append(1)
        return real_command(project_root) if len(planned) == 1 else ["mvn"]

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(planner, "maven_command", maven_disappears)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "mvn" else real_which(name, *a, **k))
    steps = [("Adding paged query by status.", scenario.round1_files()), "Done."]
    try:
        run = rl.run_sample(root, monkeypatch, rl.cot_script(steps), rl.fc_script(steps), "cot")
    finally:
        monkeypatch.undo()
    for round_name, (_, text) in zip(ROUND_NAMES, check_logs(root, "project_tests")):
        save(f"judge/W3-5.maven.{round_name}.log", text)

    save("cases/W3-5.json", {
        "outcome": outcome(run.result),
        "baseline": [e for e in verification_events(run.coder) if e["kind"] == "baseline_result"],
        "project_tests": verification_events(run.coder, "project_tests"),
        "maven_runs": len(run.mvn_runs),
        "how_maven_went_missing": "after the baseline, the wrapper resolved to nothing and PATH had no mvn",
    })


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="w3-evidence-"))
    environment()
    w3_1()
    w3_2(tmp)
    w3_3(tmp, "cot")
    w3_3(tmp, "function-calling")
    w3_4(tmp)
    w3_5(tmp)
    tests_output()
    sanitize_text_artifacts()
    print("cases:", sorted(p.name for p in (OUT / "cases").iterdir()))
    print("judge:", sorted(p.name for p in (OUT / "judge").iterdir()))


# ---------------------------------------------------------------------------
# raw test outputs
# ---------------------------------------------------------------------------

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TEXT_ARTIFACTS = (
    "baseline_pytest_before_changes.txt", "full_pytest_after_changes.txt",
    "tui_checks.txt", "ruff_gate.txt",
)


def tests_output() -> None:
    """The two W3 test modules with the real toolchains switched on."""
    env = dict(os.environ, AICODER_REAL_TOOLS="1")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "aicoder/tests/test_project_verification.py", "aicoder/tests/test_repair_loop.py"],
        capture_output=True, encoding="utf-8", errors="replace", env=env,
    )
    save("w3_tests_output.txt", ANSI.sub("", proc.stdout + proc.stderr) + f"\nexit={proc.returncode}\n")


def sanitize_text_artifacts() -> None:
    """The raw outputs recorded by hand (pytest, npm, ruff) are kept as they
    were, minus terminal colours and private paths."""
    for name in TEXT_ARTIFACTS:
        path = OUT / name
        if path.exists():
            text = ANSI.sub("", path.read_text(encoding="utf-8", errors="replace"))
            path.write_text(mask(text), encoding="utf-8", newline="\n")
            leaks = [raw for raw, _ in private_pairs() if raw in path.read_text(encoding="utf-8")]
            assert not leaks, f"{name} would leak private paths: {leaks!r}"


if __name__ == "__main__":
    main()
