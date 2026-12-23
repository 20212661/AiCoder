#!/usr/bin/env python3
"""Read-only acceptance judge for examples/order-service (W3 / H08).

Runs the SAME external tests against any working copy of the sample:

    python examples/order-service-acceptance/judge.py --sample examples/order-service

The sample directory is only read.  Its ``src/main/java`` is compiled together
with the acceptance tests by the judge's own ``pom.xml``, in a temporary build
directory, so nothing is ever written into the sample, and the sample's own
``pom.xml`` and tests play no part in the verdict.  The tests go through the
HTTP interface only, so the original version, the reference solution and a
model's patch are all judged by one piece of code.

Exit codes: ``0`` every requirement passed, ``1`` at least one failed,
``2`` the build itself failed (no test could run) or the judge was misused.

Private paths (the sample's location, the temp dir) never appear in the
output: they are reported as ``<sample>`` and ``<tmp>``.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TextIO

HERE = Path(__file__).resolve().parent
DEFAULT_SAMPLE = HERE.parent / "order-service"

#: test method -> requirement id.  One test per requirement, by convention.
REQUIREMENTS: dict[str, str] = {
    "statusFilterKeepsOnlyMatchingOrdersInOrder": "status_filter",
    "lastPageIsPartialAndPagesBeyondTheEndAreEmpty": "page_boundary",
    "pagesInSequenceNeitherRepeatNorSkip": "cross_page_no_dup_no_loss",
    "statusWithNoOrdersGivesAnEmptyPage": "empty_result",
    "oldApiStillReturnsTheFullArray": "old_api_compatible",
}

TIMEOUT_S = 900


def maven_command(project: Path) -> list[str]:
    """The project's Maven Wrapper, started without a shell.

    Windows runs ``mvnw.cmd``; elsewhere the POSIX script is handed to ``sh``
    so it works even when the executable bit was lost (e.g. on checkout).
    """
    if os.name == "nt":
        return [str(project / "mvnw.cmd")]
    return ["sh", str(project / "mvnw")]


def maven_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Maven output pinned to English UTF-8 so failure text can be parsed the
    same way on every machine, whatever the system locale."""
    env = dict(os.environ)
    env["MAVEN_OPTS"] = (
        env.get("MAVEN_OPTS", "")
        + " -Duser.language=en -Duser.country=US -Dfile.encoding=UTF-8"
          " -Dstdout.encoding=UTF-8 -Dstderr.encoding=UTF-8"
    ).strip()
    if extra:
        env.update(extra)
    return env


def judge(
    sample: Path,
    *,
    build_dir: Path | None = None,
    log: TextIO | None = None,
    offline: bool = False,
    keep_build: bool = False,
) -> dict:
    """Compile *sample*'s main sources with the acceptance tests and run them."""
    sample = Path(sample).resolve()
    if not (sample / "src" / "main" / "java").is_dir():
        raise FileNotFoundError(f"not an order-service working copy: {sample}")
    build = Path(build_dir) if build_dir else Path(tempfile.mkdtemp(prefix="order-acceptance-"))
    build.mkdir(parents=True, exist_ok=True)

    argv = maven_command(HERE) + ["-B", *(["-o"] if offline else []), "test"]
    env = maven_env({"ORDER_SAMPLE_DIR": str(sample), "ORDER_JUDGE_BUILD_DIR": str(build)})
    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv, cwd=str(HERE), env=env, capture_output=True, timeout=TIMEOUT_S,
        )
        output, exit_code = proc.stdout + proc.stderr, proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        output, exit_code = (exc.stdout or b"") + (exc.stderr or b""), None
        timed_out = True
    duration = round(time.monotonic() - started, 1)

    text = output.decode("utf-8", errors="replace").replace("\r\n", "\n")
    if log is not None:
        log.write(text)

    cases = _read_reports(build)
    result = {
        "sample": sample.name,
        "exit_code": exit_code,
        "duration_s": duration,
        "build": "ok" if cases else ("timeout" if timed_out else "failed"),
        "tests": {
            "passed": sum(1 for c in cases if c["status"] == "passed"),
            "failed": sum(1 for c in cases if c["status"] == "failed"),
            "errors": sum(1 for c in cases if c["status"] == "error"),
        },
        "requirements": [_requirement(c) for c in cases],
        "build_error": "" if cases else _build_error(text),
        "log": _mask(str(log.name)) if log is not None and hasattr(log, "name") else "",
    }
    if not keep_build and not build_dir:
        import shutil

        shutil.rmtree(build, ignore_errors=True)
    return result


def _read_reports(build: Path) -> list[dict]:
    """Every test case of the surefire XML reports, in file / document order."""
    cases: list[dict] = []
    for report in sorted((build / "surefire-reports").glob("TEST-*.xml")):
        for case in ET.parse(report).getroot().iter("testcase"):
            problem, kind = None, "passed"
            for tag, status in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
                found = case.find(tag)
                if found is not None:
                    problem, kind = found, status
                    break
            cases.append({
                "class": case.get("classname", ""),
                "name": case.get("name", ""),
                "status": kind,
                "message": (problem.get("message") or (problem.text or "").strip() or kind)
                if problem is not None else "",
            })
    return cases


def _requirement(case: dict) -> dict:
    message = case["message"]
    if len(message) > 300:
        message = message[:300] + "..."
    return {
        "id": REQUIREMENTS.get(case["name"], case["name"]),
        "test": f"{case['class']}.{case['name']}",
        "status": case["status"],
        "message": message,
    }


def _build_error(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if "[ERROR]" in line]
    return "\n".join(lines[:12]) if lines else text[-600:].strip()


def _mask(text: str) -> str:
    for raw, token in (
        (str(tempfile.gettempdir()), "<tmp>"),
        (str(Path.home()), "<home>"),
    ):
        if raw:
            text = text.replace(raw, token).replace(raw.replace("\\", "/"), token)
    return text


def format_report(result: dict) -> str:
    """The table judge.py prints; evidence files keep it verbatim."""
    lines = [
        f"sample: {result['sample']}   build: {result['build']}   "
        f"maven exit code: {result['exit_code']}   {result['duration_s']}s",
        f"tests: {result['tests']['passed']} passed, {result['tests']['failed']} failed, "
        f"{result['tests']['errors']} errors",
        "",
        f"{'requirement':28} {'result':8} test",
    ]
    for r in result["requirements"]:
        failed = r["status"] != "passed"
        detail = r["test"] + (f"  —  {r['message'].splitlines()[0]}" if failed else "")
        lines.append(f"{r['id']:28} {r['status']:8} {detail}")
    if result["build_error"]:
        lines += ["", "build output:", result["build_error"]]
    missing = sorted(set(REQUIREMENTS.values()) - {r["id"] for r in result["requirements"]})
    if missing:
        lines += ["", "requirements with no test result: " + ", ".join(missing)]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only acceptance judge for order-service.")
    parser.add_argument("--sample", type=Path, default=DEFAULT_SAMPLE,
                        help="working copy of the sample to judge (default: ../order-service)")
    parser.add_argument("--json", type=Path, help="also write the structured result here")
    parser.add_argument("--log", type=Path, help="keep the full Maven output here")
    parser.add_argument("--build-dir", type=Path, help="build directory (default: a temp dir)")
    parser.add_argument("--offline", action="store_true", help="pass -o to Maven")
    args = parser.parse_args(argv)

    try:
        log = args.log.open("w", encoding="utf-8", newline="\n") if args.log else None
        try:
            result = judge(args.sample, build_dir=args.build_dir, log=log, offline=args.offline)
        finally:
            if log is not None:
                log.close()
    except FileNotFoundError as exc:
        print(f"judge: {exc}", file=sys.stderr)
        return 2

    report = format_report(result)
    print(report)
    if args.json:
        payload = dict(result)
        payload["report"] = report
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        args.json.write_text(text, encoding="utf-8")

    requirements = result["requirements"]
    passed = (
        result["build"] == "ok"
        and {r["id"] for r in requirements} == set(REQUIREMENTS.values())
        and all(r["status"] == "passed" for r in requirements)
    )
    if passed:
        return 0
    return 2 if result["build"] != "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
