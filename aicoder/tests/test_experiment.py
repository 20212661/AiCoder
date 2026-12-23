"""Tests for the A/B experiment — plan, records, budget guard, summary (W6 / H18).

The plan and the summary are pure functions and are tested with synthetic
records; the run itself is exercised with the scripted model, which is the
dry run the stage allows without a key.
"""
import json

import pytest

from aicoder.benchmark import experiment as x
from aicoder.benchmark.experiment import (
    DEFAULT_CONFIG,
    PLAN_FILE,
    RECORDS_FILE,
    SUMMARY_FILE,
    config_hash,
    load_config,
    plan_slots,
    read_records,
    recompute,
    render_summary_ab,
    run_experiment,
)


def record(slot: int, group: str, task_id: str, **fields) -> dict:
    base = {"experiment": "repair-loop", "config_hash": "h1", "commit": "c1", "slot": slot, "round": (slot - 1) // 12 + 1,
            "group": group, "task_id": task_id, "started": True, "not_run_reason": "", "status": "succeeded",
            "finish_reason": "checks_passed", "reported_success": True, "judge_pass": True, "environment_error": False,
            "first_required_check_failed": False, "latency_s": 10.0, "model_calls": 3, "tool_calls": 2,
            "input_tokens": 3000, "output_tokens": 300, "token_quality": "measured", "cost_usd": 0.01,
            "model_kind": "real", "model": "m"}
    return {**base, **fields}


class TestPlan:
    def test_thirty_six_slots_in_three_draws(self):
        slots = plan_slots(DEFAULT_CONFIG)
        assert len(slots) == 36 and [s.index for s in slots] == list(range(1, 37))
        assert sorted({s.round for s in slots}) == [1, 2, 3]
        for round_ in (1, 2, 3):
            drawn = [(s.task_id, s.group) for s in slots if s.round == round_]
            assert sorted(drawn) == sorted((task, group) for task in DEFAULT_CONFIG["tasks"] for group in ("A", "B"))
        assert slots[0].index == 1 and slots[0].round == 1

    def test_the_order_is_a_function_of_the_seed(self):
        first = plan_slots(DEFAULT_CONFIG)
        again = plan_slots(dict(DEFAULT_CONFIG))
        assert first == again, "the same configuration gives the same order"
        other = plan_slots({**DEFAULT_CONFIG, "seed": DEFAULT_CONFIG["seed"] + 1})
        assert other != first, "another seed gives another order"
        assert sorted((s.task_id, s.group) for s in other) == sorted((s.task_id, s.group) for s in first)

    def test_sizes_and_tasks_are_checked(self):
        with pytest.raises(ValueError, match="24 slots"):
            plan_slots({**DEFAULT_CONFIG, "tasks": DEFAULT_CONFIG["tasks"][:4]})
        with pytest.raises(ValueError, match="unknown task"):
            plan_slots({**DEFAULT_CONFIG, "tasks": DEFAULT_CONFIG["tasks"][:5] + ["nope"]})
        assert len(plan_slots({**DEFAULT_CONFIG, "tasks": DEFAULT_CONFIG["tasks"][:4], "any_size": True})) == 24

    def test_config_hash_covers_what_must_not_change(self):
        base = config_hash(DEFAULT_CONFIG)
        assert base == config_hash({**DEFAULT_CONFIG, "max_total_usd": 5.0}), "the cap is not part of the design"
        assert base != config_hash({**DEFAULT_CONFIG, "seed": 1})
        assert base != config_hash({**DEFAULT_CONFIG, "groups": {"A": {}, "B": {}, "C": {}}})

    def test_load_config_fills_the_stage_defaults(self, tmp_path):
        path = tmp_path / "ab.json"
        path.write_text(json.dumps({"name": "mine", "tasks": DEFAULT_CONFIG["tasks"], "max_total_usd": 2}), encoding="utf-8")
        config = load_config(path)
        assert config["name"] == "mine" and config["repeats"] == 3 and config["max_total_usd"] == 2
        assert sorted(config["groups"]) == ["A", "B"]
        (tmp_path / "bad.json").write_text("[]", encoding="utf-8")
        with pytest.raises(ValueError):
            load_config(tmp_path / "bad.json")


class TestRecompute:
    def test_the_figures_of_a_complete_experiment(self):
        records = []
        for slot in range(1, 37):
            group = "AB"[(slot - 1) % 2] if slot <= 12 else "AB"[slot % 2]  # whatever: both groups in every round
            repair = slot % 3 == 0
            records.append(record(slot, group, DEFAULT_CONFIG["tasks"][(slot - 1) % 6],
                                  judge_pass=(group == "B" or not repair),
                                  reported_success=(group == "B" or not repair),
                                  first_required_check_failed=repair))
        summary = recompute(records)
        assert (summary["slots"], summary["complete"], summary["comparable"]) == (36, True, True)
        assert summary["model_kind"] == "real" and summary["counts_as_model_result"] is True
        assert summary["conclusion"].startswith("COMPLETE EXPERIMENT")
        assert summary["comparison"]["task_pass_rate"]["B_minus_A"] is not None
        assert summary["comparison"]["repair_success_rate"]["B_fraction"] == "6/6"
        assert set(summary["per_task"]) == set(DEFAULT_CONFIG["tasks"])
        text = render_summary_ab(summary)
        assert "B − A" in text and "COMPLETE EXPERIMENT" in text

    def test_a_slot_that_did_not_run_makes_the_experiment_incomplete(self):
        records = [record(slot, "AB"[slot % 2], "add_validation") for slot in range(1, 36)]
        records.append(record(36, "B", "add_validation", started=False, not_run_reason="budget cap: reached",
                              status="", reported_success=False, judge_pass=False, latency_s=None))
        summary = recompute(records)
        assert not summary["complete"] and summary["not_run_reasons"] == {"budget cap: reached": 1}
        assert summary["conclusion"].startswith("INCOMPLETE: 1 of 36")
        assert summary["comparison"] is not None, "the partial figures are shown — and marked incomplete"
        text = render_summary_ab(summary)
        assert "INCOMPLETE" in text

    def test_scripted_records_are_a_dry_run(self):
        summary = recompute([record(slot, "AB"[slot % 2], "add_validation", model_kind="scripted") for slot in range(1, 37)])
        assert summary["counts_as_model_result"] is False
        assert summary["conclusion"].startswith("DRY RUN")

    def test_records_of_two_configurations_are_not_comparable(self):
        records = [record(slot, "A", "add_validation") for slot in range(1, 19)]
        records += [record(slot, "B", "add_validation", config_hash="h2", commit="c2") for slot in range(19, 37)]
        summary = recompute(records)
        assert not summary["comparable"] and summary["conclusion"].startswith("NOT AN EXPERIMENT RESULT")
        assert summary["config_hash"] == ["h1", "h2"]


class TestRun:
    def test_without_a_key_nothing_runs_and_nothing_is_claimed(self, tmp_path, monkeypatch):
        monkeypatch.setattr("aicoder.main._check_api_key", lambda name: None)
        out = tmp_path / "ab"
        summary = run_experiment(dict(DEFAULT_CONFIG), out, log=None)
        records = read_records(out / RECORDS_FILE)
        assert len(records) == 36 and (out / PLAN_FILE).is_file() and (out / SUMMARY_FILE).is_file()
        assert all(r["started"] is False and r["not_run_reason"] == "no API key configured for the model" for r in records)
        assert not (out / "pilot.json").exists()
        assert not summary["complete"] and summary["conclusion"].startswith("INCOMPLETE: 36 of 36")
        assert summary["groups"]["A"]["task_pass_rate"]["rate"] is None
        assert json.loads((out / SUMMARY_FILE).read_text(encoding="utf-8"))["slots"] == 36

    def test_the_plan_alone(self, tmp_path):
        out = tmp_path / "plan"
        plan = run_experiment(dict(DEFAULT_CONFIG), out, what="plan", log=None)
        assert [s["index"] for s in plan["slots"]] == list(range(1, 37))
        assert (out / PLAN_FILE).is_file() and not (out / RECORDS_FILE).exists()

    def test_a_cap_the_pilot_cannot_vouch_for_stops_every_slot(self, tmp_path, monkeypatch):
        """A pilot with no cost figure; with a cap on real runs that is enough
        to refuse to go on — and to say why, slot by slot."""
        monkeypatch.setattr(x, "_has_key", lambda model: True)
        config = {**DEFAULT_CONFIG, "max_total_usd": 1.0}
        out = tmp_path / "ab"
        out.mkdir()
        (out / "pilot.json").write_text(json.dumps({"cost_usd": None}), encoding="utf-8")
        summary = run_experiment(config, out, what="run", log=None, keep_going_records=False)
        records = read_records(out / RECORDS_FILE)
        assert len(records) == 36 and all(not r["started"] for r in records)
        assert {r["not_run_reason"] for r in records} == {"the pilot's cost is unknown, so the cap cannot be enforced"}
        assert summary["conclusion"].startswith("INCOMPLETE: 36 of 36")

    def test_a_cap_stops_the_slots_that_would_exceed_it(self, tmp_path, monkeypatch):
        monkeypatch.setattr(x, "_has_key", lambda model: True)
        config = {**DEFAULT_CONFIG, "max_total_usd": 0.035}
        out = tmp_path / "ab"
        out.mkdir()
        (out / "pilot.json").write_text(json.dumps({"cost_usd": 0.01}), encoding="utf-8")

        class Pricey:
            """Every run costs 0.01 — as a real one would report it."""

            def __init__(self):
                self.started = 0

            def __call__(self, slot, config, *, scripted, workdir=None):
                from aicoder.benchmark.runner import TaskResult

                self.started += 1
                return TaskResult(task_id=slot.task_id, success=True, attempts=1, cost_usd=0.01, model_kind="real")

        monkeypatch.setattr(x, "_run_slot", Pricey())
        run_experiment(config, out, what="run", log=None, keep_going_records=False)
        records = read_records(out / RECORDS_FILE)
        started = [r for r in records if r["started"]]
        assert len(started) == 2, "0.01 pilot + two runs of 0.01 fit in 0.035; the third would not"
        assert all(r["not_run_reason"].startswith("budget cap") for r in records if not r["started"])

    def test_a_dry_run_with_the_scripted_model(self, tmp_path):
        config = {**DEFAULT_CONFIG, "tasks": DEFAULT_CONFIG["tasks"][:1], "any_size": True}
        summary = run_experiment(config, tmp_path / "ab", scripted=True, log=None)
        # 1 task x 2 groups x 3 repeats
        assert summary["slots"] == 6 and summary["complete"] and summary["model_kind"] == "scripted"
        assert summary["conclusion"].startswith("DRY RUN")
        records = read_records(tmp_path / "ab" / RECORDS_FILE)
        assert sorted((r["group"], r["budget"]) for r in records) == sorted(
            [("A", ["max_repairs=0"])] * 3 + [("B", ["max_repairs=2"])] * 3)
        assert {r["config_hash"] for r in records} == {config_hash(config)}

    def test_the_switch_is_the_only_difference(self, tmp_path):
        """The repair tasks with the loop switched off stop at the first failed
        check; with it on they get repaired.  Scripted, so deterministic."""
        task = "repair_pop_order"
        config = {**DEFAULT_CONFIG, "tasks": [task], "any_size": True}
        out = tmp_path / "ab"
        summary = run_experiment(config, out, scripted=True, log=None)
        a, b = summary["groups"]["A"], summary["groups"]["B"]
        assert (a["task_pass_rate"]["numerator"], b["task_pass_rate"]["numerator"]) == (0, 3)
        assert (a["first_check_failed"], b["first_check_failed"]) == (3, 3)
        assert (b["repair_success_rate"]["numerator"], b["repair_success_rate"]["denominator"]) == (3, 3)
        assert set(a["failure_classes"]) == {"failed:preexisting_failures"} and b["failure_classes"] == {"passed": 3}
        records = read_records(out / RECORDS_FILE)
        assert all(r["status"] == "failed" for r in records if r["group"] == "A")
        assert {r["finish_reason"] for r in records if r["group"] == "A"} <= {"checks_failed", "preexisting_failures"}
        assert {r["status"] for r in records if r["group"] == "B"} == {"succeeded"}
        # every slot's workspace, with its session log, is kept under the output directory
        logs = sorted((out / x.WORKSPACES).glob("slot-*/.aicoder/events/*.jsonl"))
        assert len(logs) == 6 and all(log.stat().st_size > 0 for log in logs)

    def test_records_on_file_are_kept_and_the_rest_runs(self, tmp_path):
        out = tmp_path / "ab"
        out.mkdir()
        config = {**DEFAULT_CONFIG, "tasks": ["add_validation"], "any_size": True}
        keep = record(1, "A", "add_validation", model_kind="scripted", config_hash=config_hash(config), commit="c1")
        x.write_records(out / RECORDS_FILE, [keep])
        summary = run_experiment(config, out, scripted=True, log=None)
        records = read_records(out / RECORDS_FILE)
        assert len(records) == 6 and records[0] == keep
        # the kept record names another commit: the experiment is no longer comparable
        assert summary["comparable"] is False and "c1" in summary["commit"]

    def test_each_record_names_its_slot_group_and_design(self):
        slot = plan_slots(DEFAULT_CONFIG)[4]
        from aicoder.benchmark.runner import TaskResult

        result = TaskResult(task_id=slot.task_id, success=True, attempts=1, model_kind="scripted", model="scripted")
        one = x.record_of(slot, DEFAULT_CONFIG, result)
        assert (one["slot"], one["round"], one["group"], one["repeat"], "order" in one) == (5, 1, slot.group, 1, True)
        assert one["group_label"] == DEFAULT_CONFIG["groups"][slot.group]["label"]
        assert one["budget"] == DEFAULT_CONFIG["groups"][slot.group]["budget"]
        assert one["config_hash"] == config_hash(DEFAULT_CONFIG) and one["commit"]
        assert one["failure_class"] == "passed_unreported" and one["model_kind"] == "scripted"
        skipped = x.record_of(slot, DEFAULT_CONFIG, None, "no API key configured for the model")
        assert skipped["started"] is False and skipped["not_run_reason"].startswith("no API key")
        assert skipped["status"] == "" and skipped["judge_pass"] is False and skipped["latency_s"] is None
        assert skipped["failure_class"] == "not_run"
