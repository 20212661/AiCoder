"""Shared helpers of the W3 test modules (not a test module itself)."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

#: The real-toolchain acceptance cases (real ``tsc`` on aicoder-tui, the
#: Maven wrapper and the external judge) are opt-in: they need Node and the
#: TUI's node_modules, a JDK and — on first use — the network.  Their output
#: is the stage's evidence.
REAL_TOOLS = os.environ.get("AICODER_REAL_TOOLS") == "1"

REPO = Path(__file__).resolve().parents[2]
ACCEPTANCE = REPO / "examples" / "order-service-acceptance"

needs_real_tools = pytest.mark.skipif(
    not REAL_TOOLS,
    reason="set AICODER_REAL_TOOLS=1 — needs Node + the TUI's node_modules, "
           "a JDK and the Maven wrapper",
)


def acceptance_module(name: str):
    """``examples/order-service-acceptance/<name>.py`` — the judge and the
    scenario are plain scripts, loaded by path (they are not a package)."""
    location = ACCEPTANCE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"w3_acceptance_{name}", location)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
