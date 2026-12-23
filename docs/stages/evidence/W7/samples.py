"""The two isolated trusted sample copies of W7 (docs/stages/W7.md), and more.

``w7_evidence.py`` starts the real service against fresh copies made from
``aicoder-server/samples`` and a registry that names them.  A workspace holds
one task at a time, so every task of a case gets a copy of its own.  It does
not import aicoder.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent            # docs/stages/evidence/W7
REPO = HERE.parents[3]
SAMPLES = REPO / "aicoder-server" / "samples"
SCRIPTS = SAMPLES / "scripts"

DIVIDER_A_BROKEN = "def divide(a, b):\n    return a / b\n"
DIVIDER_A_FIXED = (
    "def divide(a, b):\n"
    "    if b == 0:\n"
    "        raise ValueError('b must not be zero')\n"
    "    return a / b\n"
)
DIVIDER_B_BROKEN = "def remainder(a, b):\n    return a - b * (a // b)\n"
DIVIDER_B_FIXED = (
    "def remainder(a, b):\n"
    "    if b == 0:\n"
    "        raise ValueError('b must not be zero')\n"
    "    return a % b\n"
)

#: The goals, exactly as a client states them.
GOAL_A = "divider.py 的 divide(a, b) 没有参数校验：b 为 0 时抛出 ValueError('b must not be zero')。"
GOAL_B = "divider.py 的 remainder(a, b) 没有参数校验：b 为 0 时抛出 ValueError('b must not be zero')，余数用 a % b。"

FIX, SLOW, HOLD = "divider-a.fix.json", "divider-a.slow.json", "divider-a.hold.json"
FIX_B = "divider-b.fix.json"

#: name -> (sample, script, goal, extra environment).  ``env`` injects a fault point.
REGISTRY = [
    ("divider-a", "divider-a", FIX, GOAL_A, {}),
    ("iso-a", "divider-a", FIX, GOAL_A, {}),
    ("iso-b", "divider-b", FIX_B, GOAL_B, {}),
    ("fill-1", "divider-a", SLOW, GOAL_A, {}),
    ("fill-2", "divider-a", SLOW, GOAL_A, {}),
    ("fill-3", "divider-a", SLOW, GOAL_A, {}),
    ("overflow-target", "divider-a", FIX, GOAL_A, {}),
    ("queue-target", "divider-a", FIX, GOAL_A, {}),
    ("sse-sample", "divider-a", SLOW, GOAL_A, {}),
    ("cancel-sample", "divider-a", SLOW, GOAL_A, {}),
    ("hold-cancel", "divider-a", HOLD, GOAL_A, {}),
    ("kill-sample", "divider-a", SLOW, GOAL_A, {}),
    ("crash-sample", "divider-a", FIX, GOAL_A, {"AICODER_FAULT": "w5_after_write"}),
    ("restart-hold", "divider-a", HOLD, GOAL_A, {}),
    ("restart-hold-2", "divider-a", HOLD, GOAL_A, {}),
    ("restart-queued", "divider-a", FIX, GOAL_A, {}),
]
GOALS = {name: goal for name, _sample, _script, goal, _env in REGISTRY}


def prepare(run_dir: Path) -> dict:
    """A fresh copy of every sample and the registry file that names them.

    ``run_dir`` is outside the repository: the copies are what the tasks write
    into, and the registry points only at them.
    """
    copies = run_dir / "copies"
    entries = []
    for name, sample, script, _goal, env in REGISTRY:
        copy = copies / name
        shutil.copytree(SAMPLES / sample, copy,
                        ignore=shutil.ignore_patterns("__pycache__", "*.log", ".aicoder"))
        entry = {"name": name, "path": copy.as_posix(), "script": (SCRIPTS / script).as_posix(), "approve": "edit"}
        if env:
            entry["env"] = env
        entries.append(entry)
    registry = run_dir / "workspaces.json"
    registry.write_text(json.dumps({"workspaces": entries}, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8", newline="\n")
    return {"copies": copies, "registry": registry}
