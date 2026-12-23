"""The demos under ``demos/`` run the way the README says (W8 / H22).

``demos/run_demo.py`` is what a new reader is pointed at; these tests keep
that true.  A demo is a real ``aicoder exec`` process on a clean sample — the
same bits the reader runs — so what is asserted is its exit code, the report
it wrote and the evidence under ``--out``.  The order-service demos need a
JDK and the Maven wrapper and are opt-in (``AICODER_REAL_TOOLS=1``), like the
other real-toolchain cases; demo 3 needs nothing and always runs.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from aicoder.tests.w3_harness import REPO, needs_real_tools

DRIVER = REPO / "demos" / "run_demo.py"
USER_LINE = "edited by the user while the agent was down"
AGENT_LINE = "written by the agent"


def driver():
    spec = importlib.util.spec_from_file_location("run_demo", DRIVER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # @dataclass looks its module up there
    spec.loader.exec_module(module)
    return module


def run(tmp_path: Path, *args: str) -> tuple[int, dict, str]:
    proc = subprocess.run([sys.executable, str(DRIVER), *args, "--out", str(tmp_path / "out")],
                          cwd=str(REPO), capture_output=True, encoding="utf-8", errors="replace", timeout=1800)
    output = proc.stdout + proc.stderr
    summary = tmp_path / "out" / "summary.json"
    assert summary.is_file(), output
    return proc.returncode, json.loads(summary.read_text(encoding="utf-8")), output


def line(seq: int, kind: str, payload: dict | None = None) -> str:
    return json.dumps({"schema_version": 1, "task_id": "task-1", "run_id": "run-1", "seq": seq,
                       "kind": kind, "payload": payload or {}}) + "\n"


class TestTheDriverItself:
    def test_a_good_stream_has_no_problems_and_a_broken_one_is_named(self):
        good = line(1, "run_started") + line(2, "model_call") + line(3, "run_finished", {"status": "succeeded"})
        events, problems = driver().read_stream(good)
        assert problems == [] and [e["seq"] for e in events] == [1, 2, 3]
        _, problems = driver().read_stream(line(1, "model_call") + line(2, "run_finished"))
        assert problems == ["first line is model_call, not run_started"]
        _, problems = driver().read_stream(line(1, "run_started") + line(3, "run_finished"))
        assert problems == ["line 2: seq 3 does not follow 1"]
        _, problems = driver().read_stream(line(1, "run_started") + line(2, "run_finished") + line(3, "model_call"))
        assert problems == ["a terminal state is not the last line"]
        _, problems = driver().read_stream("not json\n" + line(1, "run_started"))
        assert problems == ["line 1: not JSON"]

    def test_an_interrupted_process_is_recognised_as_such(self):
        events, _ = driver().read_stream(line(1, "run_started") + line(2, "op_started"))
        process = driver().Process(["python"], 137, 0.0, "", "", events)
        assert process.interrupted and process.result == {}

    def test_no_private_path_or_key_reaches_a_saved_file(self, tmp_path):
        mod = driver()
        mod.save(tmp_path / "ok.json", {"where": str(tmp_path), "note": "sk-short"})
        assert "<tmp>" in (tmp_path / "ok.json").read_text(encoding="utf-8")
        with pytest.raises(RuntimeError, match="would leak"):
            mod.save(tmp_path / "bad.txt", "token sk-" + "a" * 30)

    def test_a_run_that_did_not_end_as_expected_fails_the_demo(self, tmp_path):
        """The exit code means something: an expectation that does not hold
        turns the demo into a failure."""
        mod = driver()
        report = mod.Report("x", "a demo", tmp_path)
        report.check("holds", True)
        assert report.passed
        report.check("does not hold", False, "because")
        assert not report.passed and [c.ok for c in report.checks] == [True, False]


class TestDemo3InterruptedThenResumed:
    def test_the_demo_passes_its_own_expectations_and_leaves_the_evidence(self, tmp_path):
        code, summary, output = run(tmp_path, "3")
        assert code == 0, output
        [demo] = summary["demos"]
        assert demo["passed"] and len(demo["checks"]) >= 9, json.dumps(demo, ensure_ascii=False)[:3000]
        observed = demo["observed"]
        # the process really ended hard, and the resume protected the user's file
        assert observed["process_1"]["exit_code"] == 137 and observed["process_1"]["terminal"] is False
        assert AGENT_LINE in observed["process_1"]["notes_txt_after_the_crash"]
        after = observed["process_2"]["notes_txt_after_the_resume"]
        assert USER_LINE in after and AGENT_LINE not in after
        assert observed["process_2"]["status"] != "succeeded"
        assert observed["process_2"]["git_status_after"] == [" M notes.txt", "?? todo.md"]
        # the evidence a reader is told to look at
        base = tmp_path / "out" / "demo-3" / "round-1"
        names = {p.name for p in base.iterdir()}
        assert {"process-1.stdout.jsonl", "process-2.stderr.log", "report.json", "final.diff", "tasks.output.txt"} <= names
        first = [json.loads(text) for text in (base / "process-1.stdout.jsonl").read_text(encoding="utf-8").splitlines() if text.strip()]
        assert first[-1]["kind"] == "op_started" and not any(e["kind"] == "run_finished" for e in first)
        report = (base / "process-2.stderr.log").read_text(encoding="utf-8")
        assert "conflicts (1)" in report and "nothing is overwritten" in report

    def test_two_rounds_in_a_row_each_start_from_a_clean_sample(self, tmp_path):
        code, summary, output = run(tmp_path, "3", "--rounds", "2")
        assert code == 0, output
        assert len(summary["demos"]) == 2 and all(d["passed"] for d in summary["demos"])
        runs = {d["observed"]["process_1"]["notes_txt_after_the_crash"] for d in summary["demos"]}
        assert runs == {"line one\nline two\n" + AGENT_LINE + "\n"}, "each round began from the same clean sample"


@needs_real_tools
@pytest.mark.parametrize("number, status, repair_rounds, checks", [
    ("1", "succeeded", 0, 9), ("2", "succeeded", 1, 12), ("4", "failed", 1, 6)])
class TestTheOrderServiceDemos:
    def test_each_passes_its_own_expectations(self, tmp_path, number, status, repair_rounds, checks):
        code, summary, output = run(tmp_path, number)
        assert code == 0, output
        [demo] = summary["demos"]
        assert demo["passed"] and len(demo["checks"]) == checks, json.dumps(demo, ensure_ascii=False)[:3000]
        observed = demo["observed"]
        assert (observed["status"], observed["repair_rounds"]) == (status, repair_rounds)
        assert observed["exit_code"] == (0 if status == "succeeded" else 1)
        assert observed["commit"] == ""
        base = tmp_path / "out" / f"demo-{number}" / "round-1"
        assert (base / "final.diff").is_file() and (base / "judge.json").is_file()
        verdict = json.loads((base / "judge.json").read_text(encoding="utf-8"))
        passed = sum(1 for r in verdict["requirements"] if r["status"] == "passed")
        assert passed == (5 if status == "succeeded" else 2)
