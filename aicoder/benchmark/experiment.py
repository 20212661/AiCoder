"""A/B experiment — the same tasks with and without the repair loop (W6 / H18).

One switch is compared, everything else is held still:

    plan      the slots — 6 tasks x 2 groups x 3 repeats = 36 — and the order
              they run in, fixed by a seed BEFORE anything runs (three rounds;
              in each round every task meets both groups, in a drawn order, so
              time does not favour one group)
    pilot     one task once, to estimate the cost before the budget is
              committed; with a cap, a run is never started on an estimate
              that does not fit
    run       every slot: one line in ``records.jsonl`` with its result, or
              with why it did not run (no key, cap reached, cost unknown)
    summary   the metric table per group and the difference, computed from the
              records and nothing else — ``recompute`` gives the same figures
              from the file alone

Each slot is a fresh workspace and its own ``aicoder exec`` process.  A record
says which commit, model, configuration and budget it ran with, so two
records that are not comparable can be told apart.

An experiment is COMPLETE only when every slot ran; an incomplete one is
summarised (nothing is hidden) but its comparison is marked as not an
experiment result.  A scripted model gives a dry run of the machinery: it is
labelled as such on every record and never counts as a model's result.
"""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .metrics import compare, render_summary, summarize
from .runner import TaskResult, run_task
from .tasks import get_task

PLAN_FILE = "plan.json"
PILOT_FILE = "pilot.json"
RECORDS_FILE = "records.jsonl"
SUMMARY_FILE = "summary.json"
#: Under the output directory: the workspace of every slot that ran, with its
#: session log — "每题日志".  Not meant to be committed as is (the logs hold
#: local paths).
WORKSPACES = "workspaces"

#: The experiment of docs/stages/W6.md H18, as it was pre-registered.
DEFAULT_CONFIG: dict = {
    "name": "repair-loop",
    "question": "Does the bounded repair loop make more tasks pass the external judge?",
    "tasks": [
        "repair_pop_order",
        "repair_syntax_error",
        "repair_discount_bounds",
        "fix_in_billing_project",
        "move_helper_module",
        "add_validation",
    ],
    "model": "",
    "repeats": 3,
    "seed": 20261218,
    "groups": {
        "A": {"label": "repair off", "budget": ["max_repairs=0"]},
        "B": {"label": "repair on (default)", "budget": ["max_repairs=2"]},
    },
    "approve": "edit",
    "max_total_usd": None,
    "timeout_s": 1200.0,
}

SLOTS_EXPECTED = 36


@dataclass(frozen=True)
class Slot:
    index: int  # position in the plan, from 1
    round: int  # 1 .. repeats
    task_id: str
    group: str

    def to_dict(self) -> dict:
        return asdict(self)


def load_config(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("the experiment configuration must be a JSON object")
    return {**DEFAULT_CONFIG, **data}


def config_hash(config: dict) -> str:
    """Identity of everything that must not change between the slots."""
    stable = {k: config.get(k) for k in ("name", "tasks", "model", "repeats", "seed", "groups", "approve")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def plan_slots(config: dict) -> list[Slot]:
    """The 36 slots and their order — a pure function of the configuration."""
    tasks = list(config["tasks"])
    groups = sorted(config["groups"])
    repeats = int(config["repeats"])
    rng = random.Random(int(config["seed"]))
    slots: list[Slot] = []
    for round_ in range(1, repeats + 1):
        drawn = [(task_id, group) for task_id in tasks for group in groups]
        rng.shuffle(drawn)
        slots += [Slot(len(slots) + index + 1, round_, task_id, group) for index, (task_id, group) in enumerate(drawn)]
    if len(slots) != SLOTS_EXPECTED and not config.get("any_size"):
        raise ValueError(f"{len(tasks)} tasks x {len(groups)} groups x {repeats} repeats is {len(slots)} slots; "
                         f"the stage fixes 6 x 2 x 3 = {SLOTS_EXPECTED}")
    unknown = [task_id for task_id in tasks if get_task(task_id) is None]
    if unknown:
        raise ValueError(f"unknown task(s): {', '.join(unknown)}")
    return slots


def _commit() -> str:
    here = Path(__file__).resolve().parents[2]
    try:
        head = subprocess.run(["git", "-C", str(here), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=30, stdin=subprocess.DEVNULL).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(here), "status", "--porcelain"], capture_output=True, text=True,
                               timeout=30, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return f"{head[:12]}{' + uncommitted changes' if dirty else ''}" if head else "unknown"


def record_of(slot: Slot, config: dict, result: TaskResult | None, reason: str = "") -> dict:
    """One slot as a record: the result, or why it did not run."""
    record = dict(result.to_record()) if result is not None else TaskResult(task_id=slot.task_id).to_record()
    record.update({
        "experiment": config["name"], "config_hash": config_hash(config), "commit": _commit(),
        "slot": slot.index, "round": slot.round, "order": slot.index, "group": slot.group,
        "repeat": slot.round, "group_label": config["groups"][slot.group].get("label", slot.group),
        "budget": list(config["groups"][slot.group].get("budget") or []),
        "model": record.get("model") or config.get("model") or "",
    })
    if reason:
        record.update(started=False, not_run_reason=reason, status="", finish_reason="", reported_success=False,
                      judge_pass=False, environment_error=False, first_required_check_failed=False, latency_s=None)
    return record


def pilot_slot(config: dict) -> Slot:
    """One run to estimate the cost: the first task, once, in the group that
    does more work (the repair on)."""
    group = "B" if "B" in config["groups"] else sorted(config["groups"])[0]
    return Slot(0, 0, config["tasks"][0], group)


def _run_slot(slot: Slot, config: dict, *, scripted: bool, workdir=None) -> TaskResult:
    """One slot in a workspace of its own.  With *workdir* the workspace is
    kept — its session log is the slot's log — and started empty."""
    if workdir:
        shutil.rmtree(workdir, ignore_errors=True)
    return run_task(get_task(slot.task_id), config.get("model") or None, scripted=scripted,
                    workdir=str(workdir) if workdir else None,
                    approve=config.get("approve", "edit"),
                    budget=tuple(config["groups"][slot.group].get("budget") or ()),
                    timeout=float(config.get("timeout_s") or 1200.0))


def _has_key(model: str | None) -> bool:
    from ..main import _check_api_key
    from ..models import DEFAULT_MODEL_NAME

    return bool(_check_api_key(model or DEFAULT_MODEL_NAME))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def read_records(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_records(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in sorted(
        records, key=lambda r: r.get("slot", 0))), encoding="utf-8")


def recompute(records: list[dict]) -> dict:
    """The summary of an experiment from its records alone."""
    groups = sorted({r.get("group") for r in records if r.get("group")})
    hashes = sorted({r.get("config_hash") for r in records})
    commits = sorted({r.get("commit") for r in records})
    kinds = {r.get("model_kind") or "" for r in records}
    kind = kinds.pop() if len(kinds) == 1 else "mixed"
    per_group = {group: summarize([r for r in records if r.get("group") == group]) for group in groups}
    tasks = sorted({r.get("task_id") for r in records})
    per_task = {
        task_id: {group: {"passed": sum(1 for r in records if r.get("task_id") == task_id and r.get("group") == group
                                        and r.get("judge_pass")),
                          "started": sum(1 for r in records if r.get("task_id") == task_id and r.get("group") == group
                                         and r.get("started"))}
                  for group in groups}
        for task_id in tasks
    }
    everything = summarize(records)
    comparable = len(hashes) == 1 and len(commits) == 1
    return {
        "experiment": next((r.get("experiment") for r in records), ""),
        "slots": len(records),
        "config_hash": hashes[0] if len(hashes) == 1 else hashes,
        "commit": commits[0] if len(commits) == 1 else commits,
        "model": next((r.get("model") for r in records), ""),
        "model_kind": kind,
        "counts_as_model_result": kind == "real",
        "comparable": comparable,
        "complete": everything["complete"],
        "not_run_reasons": everything["not_run_reasons"],
        "failure_classes": everything["failure_classes"],
        "all": everything,
        "groups": per_group,
        "comparison": compare(per_group[groups[0]], per_group[groups[1]]) if len(groups) == 2 else None,
        "per_task": per_task,
        "conclusion": _conclusion(everything, comparable, kind),
    }


def _conclusion(summary: dict, comparable: bool, kind: str) -> str:
    if not comparable:
        return "NOT AN EXPERIMENT RESULT: the records were not all made with the same configuration and commit."
    if not summary["complete"]:
        return (f"INCOMPLETE: {summary['not_run']} of {summary['slots']} slots did not run "
                f"({summary['not_run_reasons']}). Nothing is claimed about the difference between the groups.")
    if kind != "real":
        return "DRY RUN: a scripted model, not a model's result. It shows the machinery works; it says nothing about any model."
    return ("COMPLETE EXPERIMENT: every slot ran. The figures are small samples (3 repeats per task and group) — "
            "they show trends and failures to look at, not a measured improvement.")


def render_summary_ab(summary: dict) -> str:
    lines = [f"A/B experiment {summary['experiment']}  ({summary['model_kind']} model: {summary['model'] or 'default'})",
             f"  commit {summary['commit']}   configuration {summary['config_hash']}"]
    for group, figures in summary["groups"].items():
        lines += ["", f"Group {group}"]
        lines.append(render_summary(figures))
    comparison = summary.get("comparison")
    if comparison:
        lines += ["", "  B − A"]
        for name in ("task_pass_rate", "false_completion_rate", "repair_success_rate"):
            row = comparison[name]
            rate = "n/a" if row["B_minus_A"] is None else f"{row['B_minus_A'] * 100:+.1f} points"
            lines.append(f"    {name:<22} {row['A_fraction']:>7} → {row['B_fraction']:<7} {rate}")
        for name in ("model_calls", "input_tokens", "output_tokens", "latency_median_s", "cost_total_usd", "cost_per_pass_usd"):
            row = comparison[name]
            delta = "n/a" if row["B_minus_A"] is None else f"{row['B_minus_A']:+}"
            lines.append(f"    {name:<22} {row['A']} → {row['B']}   ({delta})")
    lines += ["", f"  {summary['conclusion']}"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# running it
# ---------------------------------------------------------------------------


def run_experiment(config: dict, out: str | Path, *, scripted: bool = False, what: str = "all",
                   log=print, keep_going_records: bool = True) -> dict:
    """``what`` is ``plan``, ``pilot``, ``run`` or ``all``.  Returns the
    summary (``plan`` returns the plan)."""
    out = Path(out)
    slots = plan_slots(config)
    if what in ("plan", "all"):
        write_json(out / PLAN_FILE, {"config": config, "config_hash": config_hash(config), "commit": _commit(),
                                     "slots": [s.to_dict() for s in slots]})
        if log:
            log(f"{len(slots)} slots planned -> {out / PLAN_FILE} (configuration {config_hash(config)})")
        if what == "plan":
            return {"slots": [s.to_dict() for s in slots]}

    if not scripted and not _has_key(config.get("model") or None):
        # every slot is recorded, none is run: the experiment is "not run", not "failed"
        records = [record_of(slot, config, None, "no API key configured for the model") for slot in slots]
        write_records(out / RECORDS_FILE, records)
        summary = recompute(records)
        write_json(out / SUMMARY_FILE, summary)
        if log:
            log("No API key configured: no slot was run. The plan and the empty records are written; "
                "the experiment is marked not run.")
            log(render_summary_ab(summary))
        return summary

    if what in ("pilot", "all"):
        pilot = _run_slot(pilot_slot(config), config, scripted=scripted, workdir=out / WORKSPACES / "pilot")
        pilot_record = record_of(pilot_slot(config), config, pilot)
        write_json(out / PILOT_FILE, pilot_record)
        if log:
            log(f"pilot: {pilot.status}/{pilot.finish_reason}  judge {'passed' if pilot.success else 'failed'}  "
                f"{pilot.latency_s}s  cost {pilot.cost_usd if pilot.cost_usd is not None else 'unknown'} USD")
    else:
        pilot_record = json.loads((out / PILOT_FILE).read_text(encoding="utf-8")) if (out / PILOT_FILE).is_file() else {}

    if what == "pilot":
        return {"pilot": pilot_record}

    # -- the budget: what was spent, what one run costs, what may still start
    cap = None if scripted else config.get("max_total_usd")  # a dry run costs nothing
    per_run = pilot_record.get("cost_usd") if pilot_record else None
    spent = float(pilot_record.get("cost_usd") or 0.0) if pilot_record else 0.0
    stop = ""
    if cap is not None and per_run is None:
        stop = "the pilot's cost is unknown, so the cap cannot be enforced"

    records: list[dict] = []
    done: dict[int, dict] = {}
    if keep_going_records and (out / RECORDS_FILE).is_file():
        for record in read_records(out / RECORDS_FILE):
            if record.get("config_hash") == config_hash(config) and (record.get("started") or record.get("not_run_reason")):
                done[int(record.get("slot", 0))] = record
        if done and log:
            log(f"{len(done)} slot(s) already on record in {out / RECORDS_FILE}; they are kept")
    clock = time.monotonic()
    for slot in slots:
        if slot.index in done:
            records.append(done[slot.index])
            continue
        if not stop and cap is not None and spent + float(per_run) > float(cap):
            stop = f"budget cap: {spent:.4f} USD spent + about {per_run:.4f} USD per run would exceed {cap} USD"
        if stop:
            records.append(record_of(slot, config, None, stop))
            continue
        result = _run_slot(slot, config, scripted=scripted, workdir=out / WORKSPACES / f"slot-{slot.index:02d}")
        record = record_of(slot, config, result)
        if not result.attempts:
            record.update(started=False, not_run_reason=result.error or "not run")
        if result.cost_usd is not None:
            spent += float(result.cost_usd)
        records.append(record)
        write_records(out / RECORDS_FILE, records)
        if log:
            log(f"slot {slot.index:>2}/{len(slots)}  round {slot.round}  {slot.group}  {slot.task_id:<26} "
                f"{'PASS' if result.success else 'FAIL'}  {result.status}/{result.finish_reason}  "
                f"{result.latency_s}s  model={result.model_calls}"
                + (f"  cost={result.cost_usd}" if result.cost_usd is not None else "")
                + (f"  err={result.error[:120]}" if result.error else ""))
    write_records(out / RECORDS_FILE, records)
    summary = recompute(records)
    summary["wall_seconds"] = round(time.monotonic() - clock, 1)
    write_json(out / SUMMARY_FILE, summary)
    if log:
        log("")
        log(render_summary_ab(summary))
        log(f"records -> {out / RECORDS_FILE}, summary -> {out / SUMMARY_FILE}")
    return summary
