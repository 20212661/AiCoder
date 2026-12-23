"""W6 evidence generator — the acceptance cases W6-1 … W6-5 (docs/stages/W6.md).

Run from the repo root with the dev venv (no API key needed; nothing here
calls a model):

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W6\\w6_evidence.py

Everything comes from real processes: ``aicoder exec --json`` in temporary
workspaces with the scripted model, the judge self-test, the 32-task no-key
regression, two tasks at the same time, and the A/B experiment — its plan,
its records and its summary.  For every case the pass conditions of the stage
table are evaluated against the bytes, the exit codes, the files and git, and
saved next to what they were computed from.  Nothing accepts "a method ran".

    cases/W6-1.json   the exec protocol: exit codes, stdout, stderr, terminal
                      state, an interrupted process, --resume-task
    protocol/*.jsonl  the raw standard output of each W6-1 scenario
    cases/W6-2.json   the judge self-test of all 32 tasks, the no-key
                      regression (reference / false completion), the CI step
    cases/W6-3.json   two tasks on same-named files at the same time
    cases/W6-4.json   the A/B plan (36 slots), the records, what ran and why
    cases/W6-5.json   every figure recomputed from the raw records and
                      compared with the summary it came from
    cases/tasks.json  the task list
    ab/               the experiment: plan.json, records.jsonl, summary.json
                      (real model: not run) and ab/dryrun-scripted/ (scripted)

W5's masking is reused: <repo>, <home>, <tmp>, <python>, <user>, <sys-python>.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W6 -> repo root
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from aicoder.benchmark import experiment as x  # noqa: E402
from aicoder.benchmark import runner  # noqa: E402
from aicoder.benchmark.tasks import ALL_TASKS, CATEGORIES  # noqa: E402
from aicoder.exec_io import EXIT_CODES, read_exec_output  # noqa: E402
from aicoder.tests import w5_harness as w  # noqa: E402  (masking)
from aicoder.tests import test_benchmark as tb  # noqa: E402  (the twin tasks)
from aicoder.tests import test_exec as te  # noqa: E402  (fixtures, exec runner)

CLEAN = w.clean
MASK = w.mask


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------


def save(relative: str, content) -> None:
    path = HERE / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2, default=str) + "\n"
    text = MASK(content)
    leaks = [raw for raw, _token in w.private_pairs() if raw in text]
    assert not leaks, f"evidence would leak private paths: {leaks!r}"
    path.write_text(text, encoding="utf-8", newline="\n")


def digest(path: Path) -> str | None:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12] if Path(path).is_file() else None


def git_facts() -> dict:
    def git(*args):
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace").stdout.strip()

    return {"head": git("rev-parse", "HEAD"), "status": sorted(git("status", "--porcelain").splitlines())}


def environment() -> dict:
    import importlib.metadata as m

    def version(name: str) -> str:
        try:
            return m.version(name)
        except m.PackageNotFoundError:
            return "not installed"

    facts = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "packages": {name: version(name) for name in
                     ("langgraph", "pytest", "litellm", "GitPython", "ruff", "flake8")},
        "git": subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip(),
        "head": git_facts()["head"],
        "api_key_in_environment": sorted(k for k in os.environ if k.endswith("_API_KEY")),
        "settings_file": (Path.home() / ".aicoder" / "settings.json").is_file(),
    }
    save("environment.json", facts)
    return facts


# ---------------------------------------------------------------------------
# W6-1  the exec protocol
# ---------------------------------------------------------------------------


def _scenario(root: Path, name: str, script: list, *extra: str, fault: str = "", git: bool = False) -> dict:
    if git:
        te.git(root, "init", "-q")
    proc = te.exec_run(root, *extra, script=script, env_extra={"AICODER_FAULT": fault} if fault else None)
    stream = read_exec_output(proc.stdout)
    save(f"protocol/{name}.jsonl", proc.stdout)
    save(f"protocol/{name}.stderr.txt", proc.stderr)
    terminal = stream.terminal["payload"] if stream.terminal else None
    return {
        "argv": ["python", "-m", "aicoder", "exec", "--json", "--script", "<script>", *extra, "<goal>"],
        "fault_point": fault,
        "exit_code": proc.returncode,
        "stdout_lines": len(stream.events),
        "stdout_problems": stream.problems,
        "kinds": [e["kind"] for e in stream.events],
        "seq_first_last": [stream.events[0]["seq"], stream.events[-1]["seq"]] if stream.events else [],
        "run_ids": len({e["run_id"] for e in stream.events}),
        "task_ids": len({e["task_id"] for e in stream.events}),
        "terminal_states": [e["kind"] for e in stream.events].count("run_finished"),
        "last_kind": stream.events[-1]["kind"] if stream.events else None,
        "status": stream.status,
        "finish_reason": terminal.get("finish_reason") if terminal else None,
        "rejected": [{k: r.get(k) for k in ("tool_name", "reason", "by")} for r in (terminal or {}).get("rejected", [])],
        "unmet": (terminal or {}).get("unmet"),
        "unresolved_changes": (terminal or {}).get("unresolved_changes"),
        "stderr_lines": len([line for line in proc.stderr.splitlines() if line.strip()]),
        "stderr_has_an_event": any(line.startswith('{"schema_version"') for line in proc.stderr.splitlines()),
        "stderr_says_nobody_to_ask": "nobody to ask" in proc.stderr,
        "stderr_tail": proc.stderr.strip().splitlines()[-6:],
        "divider_fixed": (root / "divider.py").read_text(encoding="utf-8") == te.DIVIDER_FIXED,
        "files": sorted(p.name for p in root.iterdir() if p.is_file()),
    }


def w6_1(tmp: Path) -> dict:
    out: dict = {"scenarios": {}}
    edit = ("--approve", "edit")

    root = te.workspace(tmp, "ok")
    out["scenarios"]["success"] = _scenario(root, "success", te.FIX, *edit)
    root = te.workspace(tmp, "claim")
    out["scenarios"]["failure"] = _scenario(root, "failure", te.CLAIM_ONLY, *edit)
    root = te.workspace(tmp, "ask")
    out["scenarios"]["approval"] = _scenario(root, "approval", te.FIX)
    root = te.workspace(tmp, "shell")
    out["scenarios"]["unverified"] = _scenario(root, "unverified", te.SHELL_WRITE, *edit, git=True)
    root = te.workspace(tmp, "budget")
    out["scenarios"]["budget"] = _scenario(root, "budget", te.FIX, *edit, "--budget", "max_model_calls=1")

    root = te.workspace(tmp, "crash")
    crashed = _scenario(root, "interrupted", te.FIX, *edit, fault="w5_after_write")
    out["scenarios"]["interrupted"] = crashed
    first_run = read_exec_output((HERE / "protocol" / "interrupted.jsonl").read_text(encoding="utf-8")).run_id
    proc = te.exec_run(root, "--approve", "edit", "--resume-task", first_run, script=[te.say("Done.")])
    stream = read_exec_output(proc.stdout)
    save("protocol/resumed.jsonl", proc.stdout)
    save("protocol/resumed.stderr.txt", proc.stderr)
    log = te.session_events(root)
    out["scenarios"]["resumed"] = {
        "argv": ["python", "-m", "aicoder", "exec", "--json", "--script", "<script>", "--approve", "edit",
                 "--resume-task", "<run id of the interrupted attempt>"],
        "exit_code": proc.returncode,
        "stdout_lines": len(stream.events), "stdout_problems": stream.problems,
        "kinds": [e["kind"] for e in stream.events],
        "last_kind": stream.events[-1]["kind"] if stream.events else None,
        "seq_first_last": [stream.events[0]["seq"], stream.events[-1]["seq"]] if stream.events else [],
        "run_ids": len({e["run_id"] for e in stream.events}),
        "task_ids": len({e["task_id"] for e in stream.events}),
        "seq_first": stream.events[0]["seq"] if stream.events else None,
        "resumed_from": stream.of("run_started")[0].get("resumed_from") if stream.of("run_started") else None,
        "status": stream.status,
        "finish_reason": stream.terminal["payload"].get("finish_reason") if stream.terminal else None,
        "stderr_lines": len([line for line in proc.stderr.splitlines() if line.strip()]),
        "stderr_has_an_event": any(line.startswith('{"schema_version"') for line in proc.stderr.splitlines()),
        "divider_fixed": (root / "divider.py").read_text(encoding="utf-8") == te.DIVIDER_FIXED,
        "terminal_states": [e["kind"] for e in stream.events].count("run_finished"),
        "terminal_records_in_the_session_log": len([e for e in log if e["kind"] == "run_finished"]),
        "terminal_records_in_the_stream": [e["kind"] for e in stream.events].count("run_finished"),
        "stderr_report": [line for line in proc.stderr.splitlines() if "recorded, not repeated" in line or "completed steps" in line],
    }

    s = out["scenarios"]
    normal = ["success", "failure", "approval", "unverified", "budget", "resumed"]
    out["pass_conditions"] = {
        "stdout_is_parseable_line_by_line": all(
            not s[n]["stdout_problems"] and s[n]["stdout_lines"] > 0 and s[n]["kinds"][0] == "run_started" for n in normal),
        "logs_go_to_stderr_only": all(s[n]["stderr_lines"] > 0 and not s[n]["stderr_has_an_event"] for n in normal),
        "a_normal_end_has_exactly_one_terminal_state": all(
            s[n]["terminal_states"] == 1 and s[n]["last_kind"] == "run_finished" for n in normal),
        "seq_grows_by_one": all(s[n]["seq_first_last"][1] - s[n]["seq_first_last"][0] == s[n]["stdout_lines"] - 1
                                for n in normal),
        "one_run_one_task_per_stream": all(s[n]["run_ids"] == 1 and s[n]["task_ids"] == 1 for n in normal),
        "only_success_exits_zero": (
            all((s[n]["exit_code"] == 0) == (s[n]["status"] == "succeeded") for n in normal)
            and s["interrupted"]["exit_code"] != 0
            and [n for n in normal if s[n]["exit_code"] == 0] == [n for n in normal if s[n]["status"] == "succeeded"]),
        "exit_codes_follow_the_mapping": all(
            s[n]["exit_code"] == EXIT_CODES[s[n]["status"]] for n in normal) and s["resumed"]["exit_code"] == 0,
        "missing_authorisation_is_blocked": (
            s["approval"]["status"] == "blocked" and s["approval"]["finish_reason"] == "approval_unavailable"
            and [r["by"] for r in s["approval"]["rejected"]] == ["unattended"]
            and not s["approval"]["divider_fixed"] and s["approval"]["stderr_says_nobody_to_ask"]),
        "a_false_completion_is_not_a_success": (
            s["failure"]["status"] == "failed" and s["failure"]["exit_code"] == 1 and not s["failure"]["divider_fixed"]),
        "an_interrupted_process_has_no_terminal_state": (
            s["interrupted"]["exit_code"] == 137 and s["interrupted"]["terminal_states"] == 0
            and s["interrupted"]["last_kind"] != "run_finished" and s["interrupted"]["status"] == "interrupted"
            and s["interrupted"]["divider_fixed"]),
        "resume_task_continues_in_a_stream_of_its_own": (
            s["resumed"]["exit_code"] == 0 and s["resumed"]["terminal_states"] == 1 and s["resumed"]["status"] == "succeeded"
            and s["resumed"]["resumed_from"] == first_run and s["resumed"]["seq_first"] > 1
            and s["resumed"]["terminal_records_in_the_session_log"] == 2 and not s["resumed"]["stdout_problems"]),
    }
    return CLEAN(out)


# ---------------------------------------------------------------------------
# W6-2  the judges, without a key
# ---------------------------------------------------------------------------


def w6_2(tmp: Path) -> dict:
    out: dict = {}
    env = te.isolated_env(tmp)
    target = tmp / "selftest.json"
    proc = subprocess.run([sys.executable, "-m", "aicoder", "benchmark", "--selftest", "--json", str(target)],
                          cwd=str(REPO), capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=900)
    report = json.loads(target.read_text(encoding="utf-8"))  # what the command itself wrote
    save("selftest.txt", "\n".join(proc.stdout.splitlines()) + "\n")
    save("selftest.json", report)
    out["selftest"] = {
        "command": ["python", "-m", "aicoder", "benchmark", "--selftest"],
        "exit_code": proc.returncode,
        "api_keys_in_the_environment": [k for k in env if k.endswith("_API_KEY")],
        "tasks": report["tasks"], "unique_ids": report["unique_ids"],
        "initial_rejected": report["initial_rejected"],
        "reference_accepted": report["reference_accepted"],
        "bad_samples": report["bad_samples"], "bad_rejected": report["bad_rejected"],
        "problems": report["problems"],
        "per_category": {c: sum(1 for t in ALL_TASKS if t.category == c) for c in CATEGORIES},
    }

    regressions = {}
    for variant, extra, expect in (("reference", ["--script"], "pass"), ("claim", ["--script", "--claim"], "fail")):
        argv = [sys.executable, "-m", "aicoder", "benchmark", *extra, "--jobs", "4", "--expect", expect,
                "--json", str(tmp / f"scripted-{variant}.json")]
        proc = subprocess.run(argv, cwd=str(REPO), capture_output=True, encoding="utf-8", errors="replace", env=env,
                              timeout=1800)
        save(f"scripted_{variant}.txt", "\n".join(proc.stdout.splitlines()) + "\n")
        data = json.loads((tmp / f"scripted-{variant}.json").read_text(encoding="utf-8"))
        save(f"scripted_{variant}.json", data)
        regressions[variant] = {
            "command": ["python", "-m", "aicoder", "benchmark", *extra, "--jobs", "4", "--expect", expect],
            "exit_code": proc.returncode,
            "model_kind": data["model_kind"], "counts_as_model_result": data["counts_as_model_result"],
            "tasks": data["tasks"], "judge_passed": data["success"], "reported_successes": data["reported_successes"],
            "environment_errors": data["summary"]["environment_errors"],
            "per_category": {c: {"judge_passed": v["judge_passed"], "started": v["started"]}
                             for c, v in data["by_category"].items()},
            "latency_median_s": data["summary"]["latency_median_s"],
        }
    out["no_key_regression"] = regressions

    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    out["ci"] = {
        "benchmark_step": [line.strip() for line in ci.splitlines() if "benchmark" in line.lower()],
        "mentions_secrets": ci.count("secrets."),
    }
    # a scripted process never loads a provider module: read it from the process itself
    root = te.workspace(tmp, "noprovider")
    proc = te.exec_run(root, "--approve", "edit", script=te.FIX)
    out["provider"] = {
        "stderr_says_no_provider_module_was_loaded": "scripted run: no provider module was loaded" in proc.stderr,
        "exit_code": proc.returncode,
    }
    out["pass_conditions"] = {
        "thirty_two_unique_task_ids": out["selftest"]["unique_ids"] == 32,
        "every_judge_rejects_the_initial_state": out["selftest"]["initial_rejected"] == 32,
        "every_judge_rejects_every_bad_sample": out["selftest"]["bad_rejected"] == out["selftest"]["bad_samples"] > 0,
        "every_judge_accepts_the_reference": out["selftest"]["reference_accepted"] == 32,
        "no_api_key_anywhere": not out["selftest"]["api_keys_in_the_environment"],
        "ci_makes_no_real_model_request": out["ci"]["mentions_secrets"] == 0 and len(out["ci"]["benchmark_step"]) >= 3,
        "a_scripted_process_loads_no_provider_module": out["provider"]["stderr_says_no_provider_module_was_loaded"],
        "reference_solutions_all_pass_the_judges": regressions["reference"]["judge_passed"] == 32
        and regressions["reference"]["exit_code"] == 0,
        "false_completions_all_fail_and_none_is_believed": regressions["claim"]["judge_passed"] == 0
        and regressions["claim"]["reported_successes"] == 0 and regressions["claim"]["exit_code"] == 0,
        "scripted_results_are_never_a_model_result": all(r["model_kind"] == "scripted" and not r["counts_as_model_result"]
                                                         for r in regressions.values()),
    }
    return CLEAN(out)


# ---------------------------------------------------------------------------
# W6-3  two tasks at the same time
# ---------------------------------------------------------------------------


def w6_3(tmp: Path) -> dict:
    work = tmp / "parallel"
    before = git_facts()
    cwd = os.getcwd()
    report = runner.run_benchmark(tasks=tb.TWINS, scripted=True, jobs=2, workdir=work, log=None)
    after = git_facts()
    out: dict = {"cwd_unchanged": os.getcwd() == cwd, "main_repo_unchanged_while_they_ran": before == after}
    out["tasks"] = {}
    for task, result in zip(tb.TWINS, report.results):
        root = work / task.id
        logs = sorted((root / ".aicoder" / "events").glob("*.jsonl"))
        events = [json.loads(line) for log in logs for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
        out["tasks"][task.id] = {
            "goal": task.prompt,
            "status": f"{result.status}/{result.finish_reason}", "judge_passed": result.success,
            "exit_code": result.exit_code, "run_id": result.run_id, "session_id": result.session_id,
            "workspace_files": {p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob("*")) if p.is_file()
                                and ".aicoder" not in p.parts},
            "calc_mark": next((line for line in (root / "calc.py").read_text(encoding="utf-8").splitlines()
                               if line.startswith("MARK")), None),
            "event_logs": [p.relative_to(root).as_posix() for p in logs],
            "runs_opened_in_its_log": len([e for e in events if e["kind"] == "run_started"]),
            "run_ids_in_its_log": sorted({e.get("run_id") for e in events if e.get("kind") == "run_started"}),
            "events_in_the_stream": result.events, "events_in_the_log": result.log_events,
            "foreign_runs": result.foreign_runs, "model_calls": result.model_calls, "tool_calls": result.tool_calls,
        }
    shutil.rmtree(work, ignore_errors=True)  # the temporary environment is cleaned up
    out["main_repo_unchanged_after_cleanup"] = git_facts() == before
    a, b = (out["tasks"][t.id] for t in tb.TWINS)
    out["before_W6"] = "see baseline_probe_output.json: both runs landed in one workspace, one log held two runs"
    out["pass_conditions"] = {
        "both_tasks_pass_their_own_judge": all(t["judge_passed"] and t["status"] == "succeeded/checks_passed"
                                               for t in (a, b)),
        "working_directories_are_not_mixed": (
            a["workspace_files"]["calc.py"] != b["workspace_files"]["calc.py"]
            and a["calc_mark"] == "MARK = 'add'" and b["calc_mark"] == "MARK = 'sub'"
            and a["workspace_files"]["common.py"] == b["workspace_files"]["common.py"]),
        "event_logs_are_not_mixed": (
            a["runs_opened_in_its_log"] == b["runs_opened_in_its_log"] == 1
            and a["run_ids_in_its_log"] == [a["run_id"]] and b["run_ids_in_its_log"] == [b["run_id"]]
            and a["run_id"] != b["run_id"] and a["session_id"] != b["session_id"]
            and a["foreign_runs"] == b["foreign_runs"] == 0
            and a["model_calls"] == b["model_calls"] == 2 and a["tool_calls"] == b["tool_calls"] == 1),
        "the_parent_never_changed_its_directory": out["cwd_unchanged"],
        "main_repository_unchanged": (
            out["main_repo_unchanged_while_they_ran"] and out["main_repo_unchanged_after_cleanup"]
            and before["status"] == after["status"] and before["head"] == after["head"]),
    }
    out["main_repo"] = {"head_before": before["head"], "head_after": after["head"],
                        "status_entries": len(before["status"]), "status_identical": before["status"] == after["status"]}
    return CLEAN(out)


# ---------------------------------------------------------------------------
# W6-4  the A/B experiment: plan, pilot, slots
# ---------------------------------------------------------------------------


def w6_4(tmp: Path) -> dict:
    config = dict(x.DEFAULT_CONFIG)
    save("ab/ab_config.json", config)
    real = x.run_experiment(config, HERE / "ab", log=None)
    dry = x.run_experiment(config, HERE / "ab" / "dryrun-scripted", scripted=True, log=None)
    # a run that overruns is a slot on record like any other: kept, with its reason
    hurry = {**config, "name": "timeout-kept", "tasks": [config["tasks"][0]], "repeats": 1, "any_size": True, "timeout_s": 0.5}
    overrun = x.run_experiment(hurry, HERE / "ab" / "dryrun-timeout-kept", scripted=True, log=None)
    plan = json.loads((HERE / "ab" / x.PLAN_FILE).read_text(encoding="utf-8"))
    real_records = x.read_records(HERE / "ab" / x.RECORDS_FILE)
    dry_records = x.read_records(HERE / "ab" / "dryrun-scripted" / x.RECORDS_FILE)
    overrun_records = x.read_records(HERE / "ab" / "dryrun-timeout-kept" / x.RECORDS_FILE)

    # every slot's session log exists under its workspace; keep the first
    # round's twelve here (masked), then drop the workspaces: they hold local paths.
    # On a rerun the slots are already on record and their workspaces are gone;
    # the logs saved by the earlier run are then the ones kept.
    logs_kept = sorted(p.name for p in (HERE / "ab" / "dryrun-scripted" / "logs").glob("*.jsonl"))
    for slot in plan["slots"]:
        if slot["round"] != 1:
            continue
        workspace = HERE / "ab" / "dryrun-scripted" / x.WORKSPACES / f"slot-{slot['index']:02d}"
        for log in sorted(workspace.glob(".aicoder/events/*.jsonl")):
            name = f"slot-{slot['index']:02d}-{slot['group']}-{slot['task_id']}.jsonl"
            save(f"ab/dryrun-scripted/logs/{name}", log.read_text(encoding="utf-8"))
            if name not in logs_kept:
                logs_kept.append(name)
    logs_kept.sort()
    for folder in ("dryrun-scripted", "dryrun-timeout-kept"):
        shutil.rmtree(HERE / "ab" / folder / x.WORKSPACES, ignore_errors=True)

    def marks(records: list[dict], reasons: dict) -> dict:
        return {
            "slots": len(records),
            "with_a_result": sum(1 for r in records if r.get("started")),
            "with_a_reason_for_not_running": sum(1 for r in records if not r.get("started") and r.get("not_run_reason")),
            "unmarked": sum(1 for r in records if not r.get("started") and not r.get("not_run_reason")),
            "not_run_reasons": reasons,
            "timeouts_kept": sum(1 for r in records if r.get("status") == "timeout"),
            "failures_kept": sum(1 for r in records if r.get("started") and not r.get("judge_pass")),
            "statuses": sorted({f"{r.get('status')}/{r.get('finish_reason')}" for r in records if r.get("started")}),
        }

    out = {
        "config": config,
        "config_hash": x.config_hash(config),
        "plan": {"slots": len(plan["slots"]), "rounds": sorted({s["round"] for s in plan["slots"]}),
                 "first_six": plan["slots"][:6],
                 "each_round_has_every_task_in_both_groups": all(
                     sorted((s["task_id"], s["group"]) for s in plan["slots"] if s["round"] == r)
                     == sorted((t, g) for t in config["tasks"] for g in config["groups"]) for r in (1, 2, 3))},
        "real_model": {"marks": marks(real_records, real["not_run_reasons"]), "complete": real["complete"],
                       "comparable": real["comparable"],
                       "conclusion": real["conclusion"], "pilot_ran": (HERE / "ab" / x.PILOT_FILE).is_file(),
                       "groups": {g: {"started": v["started"], "task_pass_rate": v["task_pass_rate"],
                                      "false_completion_rate": v["false_completion_rate"],
                                      "repair_success_rate": v["repair_success_rate"],
                                      "cost_total_usd": v["cost_total_usd"], "latency_median_s": v["latency_median_s"]}
                                  for g, v in real["groups"].items()}},
        "dry_run_scripted": {"marks": marks(dry_records, dry["not_run_reasons"]), "complete": dry["complete"],
                             "model_kind": dry["model_kind"],
                             "counts_as_model_result": dry["counts_as_model_result"], "conclusion": dry["conclusion"],
                             "groups": {g: {"task_pass_rate": v["task_pass_rate"], "first_check_failed": v["first_check_failed"],
                                            "repair_success_rate": v["repair_success_rate"], "repaired": v["repaired"],
                                            "reported_successes": v["reported_successes"],
                                            "false_completion_rate": v["false_completion_rate"],
                                            "model_calls": v["model_calls"], "latency_median_s": v["latency_median_s"],
                                            "cost_total_usd": v["cost_total_usd"]}
                                        for g, v in dry["groups"].items()},
                             "per_task": dry["per_task"],
                             "failure_classes": {g: v["failure_classes"] for g, v in dry["groups"].items()},
                             "session_logs_kept": logs_kept},
        "timeouts_are_kept": {
            "how": "the same experiment with a per-process limit of 0.5 s (scripted)",
            "records": [{"slot": r["slot"], "group": r["group"], "started": r["started"], "status": r["status"],
                         "environment_error": r["environment_error"], "error": r.get("error")} for r in overrun_records],
            "complete": overrun["complete"], "environment_errors": overrun["all"]["environment_errors"],
        },
        "pass_conditions": {},
    }
    r, d, marks_real, marks_dry = out["real_model"], out["dry_run_scripted"], out["real_model"]["marks"], out["dry_run_scripted"]["marks"]
    out["pass_conditions"] = {
        "six_tasks_two_groups_three_repeats_is_36_slots": out["plan"]["slots"] == 36 and out["plan"]["rounds"] == [1, 2, 3]
        and out["plan"]["each_round_has_every_task_in_both_groups"],
        "every_real_slot_is_marked_with_a_result_or_a_reason": marks_real["unmarked"] == 0 and marks_real["slots"] == 36,
        "real_slots_state_why_they_did_not_run": marks_real["with_a_result"] == 0
        and marks_real["with_a_reason_for_not_running"] == 36
        and list(marks_real["not_run_reasons"]) == ["no API key configured for the model"],
        "real_experiment_is_not_marked_complete": r["complete"] is False and r["conclusion"].startswith("INCOMPLETE: 36 of 36")
        and not r["pilot_ran"],
        "no_improvement_is_claimed": all(v["task_pass_rate"]["rate"] is None for v in r["groups"].values())
        and "Nothing is claimed" in r["conclusion"],
        "the_dry_run_keeps_failures_and_marks_every_slot": marks_dry["unmarked"] == 0 and marks_dry["with_a_result"] == 36
        and marks_dry["failures_kept"] > 0,
        "complete_only_when_every_slot_ran": d["complete"] is True and r["complete"] is False,
        "timeouts_and_failures_stay_on_record": (
            out["timeouts_are_kept"]["records"] and all(
                rec["status"] == "timeout" and rec["environment_error"] for rec in out["timeouts_are_kept"]["records"])
            and marks_dry["failures_kept"] > 0),
        "the_dry_run_is_labelled_as_one": d["model_kind"] == "scripted" and d["counts_as_model_result"] is False
        and d["conclusion"].startswith("DRY RUN"),
        "every_slot_has_its_log_and_its_failure_class": (
            len(logs_kept) == 12 and all(r.get("failure_class") for r in dry_records)
            and set(d["failure_classes"]["A"]) >= {"failed:preexisting_failures", "passed"}
            and set(d["failure_classes"]["B"]) == {"passed"}),
    }
    return CLEAN(out)


# ---------------------------------------------------------------------------
# W6-5  every figure recomputed from the records
# ---------------------------------------------------------------------------


def independent(records: list[dict]) -> dict:
    """The four figures, counted here with loops of their own — not through
    ``aicoder.benchmark.metrics`` — so the comparison means something."""
    def group(rows: list[dict]) -> dict:
        started = [r for r in rows if r.get("started")]
        passed = sum(1 for r in started if r.get("judge_pass"))
        reported = [r for r in started if r.get("reported_success")]
        false = sum(1 for r in reported if not r.get("judge_pass"))
        failed_first = [r for r in started if r.get("first_required_check_failed")]
        repaired = sum(1 for r in failed_first if r.get("judge_pass"))
        costs = [r.get("cost_usd") for r in started]
        latencies = sorted(r["latency_s"] for r in started if isinstance(r.get("latency_s"), (int, float)))
        if not latencies:
            median = None
        elif len(latencies) % 2:
            median = latencies[len(latencies) // 2]
        else:  # the median of an even count is the mean of its two middle values
            median = (latencies[len(latencies) // 2 - 1] + latencies[len(latencies) // 2]) / 2
        tokens_in = [r.get("input_tokens") for r in started]
        tokens_out = [r.get("output_tokens") for r in started]
        return {
            "task_pass_rate": [passed, len(started)],
            "false_completion_rate": [false, len(reported)],
            "repair_success_rate": [repaired, len(failed_first)],
            "model_calls": sum(int(r.get("model_calls") or 0) for r in started),
            "input_tokens": None if not started or any(t is None for t in tokens_in) else sum(tokens_in),
            "output_tokens": None if not started or any(t is None for t in tokens_out) else sum(tokens_out),
            "latency_median_s": round(median, 2) if median is not None else None,
            "cost_total_usd": None if not started or any(c is None for c in costs) else round(sum(costs), 6),
            "cost_per_pass_usd": (None if not started or any(c is None for c in costs) or not passed
                                  else round(sum(costs) / passed, 6)),
        }
    return {"ALL": group(records), **{g: group([r for r in records if r.get("group") == g])
                                      for g in sorted({r.get("group") for r in records if r.get("group")})}}


def compare_figures(mine: dict, theirs: dict) -> dict:
    """Mine ([numerator, denominator] for rates, numbers or None otherwise)
    against theirs (what the summary says): consistent or not, figure by figure."""
    out = {}
    for key, value in mine.items():
        their = theirs.get(key)
        if key.endswith("_rate"):
            shown = [their["numerator"], their["denominator"], their["rate"]]
            consistent = their["rate"] is None if value[1] == 0 else abs(value[0] / value[1] - their["rate"]) < 1e-4
        else:
            shown, consistent = their, value == their
        out[key] = {"recomputed": value, "summary": shown, "consistent": consistent}
    return out


def w6_5(tmp: Path) -> dict:
    out: dict = {"experiments": {}}
    sources = {
        "ab_real_model_not_run": (HERE / "ab" / x.RECORDS_FILE, json.loads((HERE / "ab" / x.SUMMARY_FILE).read_text(encoding="utf-8"))),
        "ab_dry_run_scripted": (HERE / "ab" / "dryrun-scripted" / x.RECORDS_FILE,
                                json.loads((HERE / "ab" / "dryrun-scripted" / x.SUMMARY_FILE).read_text(encoding="utf-8"))),
    }
    for name, (path, summary) in sources.items():
        records = x.read_records(path)
        mine = independent(records)
        out["experiments"][name] = {
            "records": len(records),
            "groups": {g: compare_figures(mine[g], summary["groups"][g]) for g in summary["groups"]},
            "ALL": compare_figures(mine["ALL"], summary["all"]),
            "not_applicable": sorted(k for k, v in mine["ALL"].items() if k.endswith("_rate") and v[1] == 0),
            "blank_because_unknown": sorted(k for k in ("input_tokens", "output_tokens", "cost_total_usd", "latency_median_s")
                                            if mine["ALL"][k] is None),
        }
    for variant in ("reference", "claim"):
        data = json.loads((HERE / f"scripted_{variant}.json").read_text(encoding="utf-8"))
        records = [r for r in data["results"]]
        for r in records:  # the report stores results, not records: the fields the figures need are there
            r["started"] = r["attempts"] > 0
            r["judge_pass"] = r["success"]
        mine = independent(records)["ALL"]
        theirs = data["summary"]
        out["experiments"][f"no_key_regression_{variant}"] = {
            "records": len(records), "ALL": compare_figures(mine, theirs)}

    experiments = out["experiments"]
    consistent = all(row["consistent"] for e in experiments.values()
                     for block in list(e.get("groups", {}).values()) + [e["ALL"]] for row in block.values())
    real = experiments["ab_real_model_not_run"]
    out["pass_conditions"] = {
        "every_figure_matches_its_summary": consistent,
        "zero_denominators_are_not_applicable": (
            set(real["not_applicable"]) == {"false_completion_rate", "repair_success_rate", "task_pass_rate"}
            and all(real["groups"][g][k]["summary"][2] is None for g in real["groups"]
                    for k in ("task_pass_rate", "false_completion_rate", "repair_success_rate"))),
        "unknown_cost_is_left_blank": set(real["blank_because_unknown"]) == {
            "input_tokens", "output_tokens", "latency_median_s", "cost_total_usd"}
        and all(real["groups"][g]["cost_total_usd"]["summary"] is None for g in real["groups"]),
        "the_dry_run_figures_recompute_too": all(
            row["consistent"] for block in list(experiments["ab_dry_run_scripted"]["groups"].values())
            + [experiments["ab_dry_run_scripted"]["ALL"]] for row in block.values()),
        "no_improvement_is_reported_for_the_real_model": all(
            real["groups"][g]["task_pass_rate"]["summary"][2] is None for g in real["groups"]),
    }
    return CLEAN(out)


# ---------------------------------------------------------------------------
# the task list
# ---------------------------------------------------------------------------


def tasks_json() -> dict:
    return CLEAN({
        "tasks": len(ALL_TASKS),
        "per_category": {c: sum(1 for t in ALL_TASKS if t.category == c) for c in CATEGORIES},
        "rows": [{
            "id": t.id, "category": t.category, "description": t.description, "tags": list(t.tags),
            "required_checks": list(t.required_checks), "git": t.git, "interrupt": t.interrupt,
            "solved_files": sorted(t.solved), "bad_samples": len(t.bad_samples),
            "reference_turns": len(t.reference_script), "judge": getattr(t.validate, "__name__", "lambda"),
        } for t in ALL_TASKS],
    })


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="aicoder-w6-evidence-"))
    try:
        env = environment()
        print("environment", env["python"], env["packages"]["langgraph"], file=sys.stderr)
        save("cases/W6-1.json", w6_1(tmp))
        print("W6-1 done", file=sys.stderr)
        save("cases/W6-2.json", w6_2(tmp))
        print("W6-2 done", file=sys.stderr)
        save("cases/W6-3.json", w6_3(tmp))
        print("W6-3 done", file=sys.stderr)
        save("cases/W6-4.json", w6_4(tmp))
        print("W6-4 done", file=sys.stderr)
        save("cases/W6-5.json", w6_5(tmp))
        print("W6-5 done", file=sys.stderr)
        save("cases/tasks.json", tasks_json())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = []
    for case in ("W6-1", "W6-2", "W6-3", "W6-4", "W6-5"):
        data = json.loads((HERE / "cases" / f"{case}.json").read_text(encoding="utf-8"))
        for name, ok in data["pass_conditions"].items():
            if not ok:
                failed.append(f"{case}: {name}")
        print(f"{case}: {sum(1 for v in data['pass_conditions'].values() if v)}/{len(data['pass_conditions'])} pass conditions",
              file=sys.stderr)
    for line in failed:
        print("NOT MET", line, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
