"""W7 baseline probe — the same measurements on the code before and after W7.

Run from the repo root with the dev venv, once before the W7 changes and once
after:

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W7\\baseline_probe.py <out.json>

Only the model is scripted.  The worker is the real ``aicoder exec --json``
in a real process, with the real tools, filesystem, graph, verifier and event
store.  The probe records what it observes — never "a method ran" — and
asserts nothing about the outcome, so the same script produces both columns:

    toolchain  java, maven, the artifacts a Spring Boot service needs, the mirror
    worker     the Python worker's startup command, event fields and exit
               codes — W7's entering condition
    stop       how a running worker can be stopped: ``--stop-file``
               (recognised?), a forced termination from outside
    server     aicoder-server/: pom, sources, tests, endpoints, constraints
    ci         the jobs of the workflow, any Java step
    docs       the stage's conclusion line, the roadmap checkboxes
    samples    isolated sample copies, a registry of workspaces

Private paths are masked in the output (<repo>, <home>, <tmp>, <python>,
<user>, <sys-python>, <host>).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W7 -> repo root
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from aicoder.scripted import say, write_script  # noqa: E402
from aicoder.tests import test_exec as te  # noqa: E402  (fixtures, the isolated environment)
from aicoder.tests import w5_harness as w  # noqa: E402  (masking helpers)

ENVELOPE = ("schema_version", "task_id", "run_id", "seq", "kind", "payload")
SLEEP_SECONDS = 6
SLEEP = f'"{sys.executable}" -c "import time; time.sleep({SLEEP_SECONDS})"'


def slow_script() -> list:
    """A run with a pause in the middle: a write, a command that waits, a
    second write, the end.  Whatever stops the run is judged by ``b.txt``."""
    return [
        say("Writing a.txt.", ("write_file", {"path": "a.txt", "content": "first\n"})),
        say("Waiting.", ("run_shell", {"command": SLEEP})),
        say("Writing b.txt.", ("write_file", {"path": "b.txt", "content": "second\n"})),
        say("Done."),
    ]


# ---------------------------------------------------------------------------
# the worker
# ---------------------------------------------------------------------------


def workspace(tmp: Path, name: str) -> Path:
    return te.workspace(tmp, name, {"divider.py": te.DIVIDER_BROKEN})


def argv_for(root: Path, *args: str, script: list | None) -> list[str]:
    argv = [sys.executable, "-m", "aicoder", "exec", "--json", *args]
    if script is not None:
        write_script(root / "turns.json", script)
        argv += ["--script", str(root / "turns.json")]
    return [*argv, te.GOAL]


def parse(stdout: str) -> dict:
    """What came out, line by line — read here, not through ``aicoder.exec_io``:
    the probe must read the same way before and after the W7 changes."""
    events, not_json = [], []
    for number, raw in enumerate(stdout.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            not_json.append(number)
            continue
        if isinstance(event, dict):
            events.append(event)
    seqs = [e.get("seq") for e in events]
    kinds = [str(e.get("kind")) for e in events]
    finished = [e for e in events if e.get("kind") == "run_finished"]
    terminal = finished[-1]["payload"] if finished else {}
    envelopes = sorted({tuple(e) for e in events})
    return {
        "lines": len(events),
        "not_json_lines": not_json,
        "envelopes": [list(fields) for fields in envelopes],
        "one_envelope": len(envelopes) == 1,
        "schema_versions": sorted({e.get("schema_version") for e in events}, key=str),
        "first_kind": kinds[0] if kinds else None,
        "last_kind": kinds[-1] if kinds else None,
        "kinds": kinds,
        "kinds_before_the_tool_calls": kinds[:kinds.index("tool_call")] if "tool_call" in kinds else kinds,
        "seq_contiguous": all(b == a + 1 for a, b in zip(seqs, seqs[1:])),
        "run_ids": len({e.get("run_id") for e in events}),
        "task_ids": len({e.get("task_id") for e in events}),
        "terminal_lines": kinds.count("run_finished"),
        "terminal_status": terminal.get("status"),
        "finish_reason": terminal.get("finish_reason"),
    }


def describe(root: Path, proc, stdout: bytes, stderr: bytes) -> dict:
    text = stdout.decode("utf-8", "replace")
    err = stderr.decode("utf-8", "replace")
    b_txt = root / "b.txt"
    return {
        "exit_code": proc.returncode,
        "stdout": parse(text),
        "stdout_bytes": len(stdout),
        "stderr_lines": len([line for line in err.splitlines() if line.strip()]),
        "stderr_head": [line for line in err.splitlines() if line.strip()][:4],
        "stderr_tail": [line for line in err.splitlines() if line.strip()][-3:],
        "unrecognized_arguments": "unrecognized arguments" in err or "unrecognized option" in err.replace(":", ""),
        "files": sorted(p.name for p in root.iterdir() if p.is_file()),
        "a_txt": (root / "a.txt").read_text(encoding="utf-8") if (root / "a.txt").is_file() else None,
        "b_txt": b_txt.read_text(encoding="utf-8") if b_txt.is_file() else None,
        "divider_fixed": (root / "divider.py").read_text(encoding="utf-8") == te.DIVIDER_FIXED,
    }


def run(root: Path, *args: str, script: list | None = None, env_extra: dict | None = None) -> dict:
    argv = argv_for(root, *args, script=script)
    proc = subprocess.run(argv, cwd=str(root), capture_output=True,
                          env={**te.isolated_env(root), **(env_extra or {})}, timeout=300)
    return describe(root, proc, proc.stdout, proc.stderr)


def run_and_stop(root: Path, action: str, *args: str, env_extra: dict | None = None) -> dict:
    """Start the slow run, wait until the waiting command is on its way
    (``op_started`` after the ``run_shell`` call), then *action*:
    ``stop_file`` creates the stop file, ``terminate`` ends the process."""
    stop_file = root / "stop.requested"
    argv = argv_for(root, "--approve", "edit", *args, script=slow_script())
    proc = subprocess.Popen(argv, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**te.isolated_env(root), **(env_extra or {})})
    seen: list[dict] = []
    consumed = b""  # the lines read here are gone from the pipe: keep them for the description
    for raw in proc.stdout:
        consumed += raw
        try:
            event = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            continue
        seen.append(event)
        if event.get("kind") == "op_started" and "run_shell" in json.dumps(event.get("payload")):
            break
    acted_at = None
    if action == "stop_file":
        stop_file.write_text("cancel", encoding="utf-8")
        acted_at = len(seen)
    elif action == "terminate":
        proc.terminate()
        acted_at = len(seen)
    out, err = proc.communicate(timeout=120)
    out_dict = describe(root, proc, consumed + out, err)
    out_dict["events_read_before_the_action"] = acted_at
    out_dict["stop_file_created"] = stop_file.is_file()
    return out_dict


def probe_worker(tmp: Path) -> dict:
    edit = ("--approve", "edit")
    out: dict = {"command": "python -m aicoder exec --json [--script turns.json] [--approve TIER] <goal>"}
    root = workspace(tmp, "ok")
    out["success"] = run(root, *edit, script=te.FIX)
    root = workspace(tmp, "claim")
    out["claim_only"] = run(root, *edit, script=te.CLAIM_ONLY)
    root = workspace(tmp, "ask")
    out["approval"] = run(root, script=te.FIX)
    root = workspace(tmp, "budget")
    out["budget"] = run(root, *edit, "--budget", "max_model_calls=1", script=te.FIX)
    root = workspace(tmp, "crash")
    out["interrupted"] = run(root, *edit, script=te.FIX, env_extra={"AICODER_FAULT": "w5_after_write"})
    root = workspace(tmp, "nokey")
    out["usage_no_key"] = run(root)
    out["exit_codes"] = {name: out[name]["exit_code"] for name in
                         ("success", "claim_only", "approval", "budget", "interrupted", "usage_no_key")}
    out["terminal_statuses"] = {name: out[name]["stdout"]["terminal_status"] or out[name]["stdout"]["last_kind"]
                                for name in out["exit_codes"]}
    s = out["success"]["stdout"]
    out["envelope"] = {
        "fields": s["envelopes"][0] if s["envelopes"] else [],
        "is_the_fixed_envelope": s["envelopes"] == [list(ENVELOPE)],
        "every_line_the_same": s["one_envelope"], "schema_versions": s["schema_versions"],
        "first_kind": s["first_kind"], "last_kind": s["last_kind"],
        "seq_contiguous": s["seq_contiguous"], "run_ids": s["run_ids"], "task_ids": s["task_ids"],
        "terminal_lines": s["terminal_lines"],
    }
    return out


def probe_stop(tmp: Path) -> dict:
    out: dict = {}
    root = workspace(tmp, "flag")
    stop_file = root / "stop.requested"
    flag = run(root, "--approve", "edit", "--stop-file", str(stop_file), script=te.FIX)
    out["stop_file_option"] = {
        "exit_code": flag["exit_code"], "stdout_lines": flag["stdout"]["lines"],
        "recognised": flag["exit_code"] != 2 or flag["stdout"]["lines"] > 0,
        "unrecognized_arguments": flag["unrecognized_arguments"],
        "stderr_head": flag["stderr_head"], "divider_fixed": flag["divider_fixed"],
    }
    root = workspace(tmp, "slowstop")
    stopped = run_and_stop(root, "stop_file", "--stop-file", str(root / "stop.requested"))
    out["stop_file_during_a_run"] = {
        "exit_code": stopped["exit_code"], "lines": stopped["stdout"]["lines"],
        "last_kind": stopped["stdout"]["last_kind"], "terminal_lines": stopped["stdout"]["terminal_lines"],
        "terminal_status": stopped["stdout"]["terminal_status"],
        "finish_reason": stopped["stdout"]["finish_reason"],
        "events_read_before_the_action": stopped["events_read_before_the_action"],
        "a_txt": stopped["a_txt"], "b_txt": stopped["b_txt"], "stop_file_created": stopped["stop_file_created"],
        "stderr_head": stopped["stderr_head"],
    }
    root = workspace(tmp, "slowkill")
    killed = run_and_stop(root, "terminate")
    out["forced_termination"] = {
        "exit_code": killed["exit_code"], "lines": killed["stdout"]["lines"],
        "last_kind": killed["stdout"]["last_kind"], "terminal_lines": killed["stdout"]["terminal_lines"],
        "terminal_status": killed["stdout"]["terminal_status"],
        "events_read_before_the_action": killed["events_read_before_the_action"],
        "a_txt": killed["a_txt"], "b_txt": killed["b_txt"],
    }
    return out


# ---------------------------------------------------------------------------
# the repository
# ---------------------------------------------------------------------------


def first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def probe_toolchain() -> dict:
    def version(*argv: str) -> str:
        """The first line of a version banner.  ``java -version`` writes to
        standard error; on Windows ``mvn`` is a ``mvn.cmd``."""
        try:
            found = shutil.which(argv[0]) or argv[0]
            proc = subprocess.run([found, *argv[1:]], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=60)
            return first_line(proc.stdout + "\n" + proc.stderr)
        except (OSError, subprocess.SubprocessError) as err:
            return f"not available: {type(err).__name__}"

    repo = Path.home() / ".m2" / "repository"
    artifacts = {
        "spring-boot-starter-parent 3.5.16": repo / "org/springframework/boot/spring-boot-starter-parent/3.5.16",
        "spring-boot-starter-web 3.5.16": repo / "org/springframework/boot/spring-boot-starter-web/3.5.16",
        "spring-boot-starter-jdbc 3.5.16": repo / "org/springframework/boot/spring-boot-starter-jdbc/3.5.16",
        "spring-boot-starter-validation 3.5.16": repo / "org/springframework/boot/spring-boot-starter-validation/3.5.16",
        "spring-boot-starter-test 3.5.16": repo / "org/springframework/boot/spring-boot-starter-test/3.5.16",
        "h2 2.3.232": repo / "com/h2database/h2/2.3.232",
    }
    mirror = "https://maven.aliyun.com/repository/public/org/springframework/boot/spring-boot-starter-jdbc/3.5.16/spring-boot-starter-jdbc-3.5.16.pom"
    try:
        with urllib.request.urlopen(mirror, timeout=20) as response:
            reachable = response.status
    except OSError as err:  # noqa: BLE001
        reachable = f"not reachable: {type(err).__name__}"
    return {
        "java": first_line(version("java", "-version")),
        "maven": first_line(version("mvn", "-version")),
        "cached": {name: path.is_dir() for name, path in artifacts.items()},
        "mirror_status": reachable,
    }


ENDPOINT = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping(?:\(([^)]*)\))?")


def probe_server() -> dict:
    server = REPO / "aicoder-server"
    if not server.is_dir():
        return {"directory": False}
    sources = sorted(p for p in server.rglob("*.java") if "target" not in p.parts)
    main = [p for p in sources if "src/main/" in p.as_posix()]
    test = [p for p in sources if "src/test/" in p.as_posix()]
    text_of = lambda paths: "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in paths)  # noqa: E731
    main_text, test_text = text_of(main), text_of(test)
    pom = (server / "pom.xml").read_text(encoding="utf-8", errors="replace") if (server / "pom.xml").is_file() else ""
    schema = server / "src" / "main" / "resources" / "schema.sql"
    schema_text = schema.read_text(encoding="utf-8", errors="replace") if schema.is_file() else ""
    version = re.search(r"<artifactId>spring-boot-starter-parent</artifactId>\s*<version>([^<]+)</version>", pom)
    return {
        "directory": True,
        "parent_version": version.group(1) if version else None,
        "dependencies": re.findall(r"<artifactId>(spring-boot-starter-[a-z]+|h2)</artifactId>", pom),
        "main_sources": len(main), "test_sources": len(test),
        "test_methods": len(re.findall(r"@Test\b", test_text)),
        "test_classes": sorted(p.stem for p in test),
        "endpoints": sorted(f"{m.group(1)} {m.group(2) or ''}".strip() for m in ENDPOINT.finditer(main_text)),
        "tables": re.findall(r"^CREATE TABLE(?: IF NOT EXISTS)? (\w+)", schema_text, flags=re.M),
        "unique_constraints": re.findall(r"(?:UNIQUE|PRIMARY KEY)\s*\([^)]*\)", schema_text),
        "sse": "SseEmitter" in main_text or "text/event-stream" in main_text,
        "idempotency": "idempotency" in schema_text.lower(),
        "status_version": "version" in schema_text.lower(),
        "interrupted": "interrupted" in main_text,
        "registry": "registry" in main_text.lower(),
        "samples": sorted(p.name for p in (server / "samples").iterdir()) if (server / "samples").is_dir() else [],
    }


def probe_ci() -> dict:
    text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    jobs = re.findall(r"^  ([a-z][\w-]*):\n    runs-on:", text, flags=re.M)
    return {
        "jobs": jobs,
        "java_lines": [line.strip() for line in text.splitlines()
                       if any(word in line.lower() for word in ("mvn", "java-version", "aicoder-server", "setup-java"))],
    }


def probe_docs() -> dict:
    stage = (REPO / "docs" / "stages" / "W7.md").read_text(encoding="utf-8")
    roadmap = (REPO / "docs" / "harness-roadmap.md").read_text(encoding="utf-8")
    conclusion = re.search(r"阶段结论 \*\*([^*]+)\*\*", stage)
    # only the results table, under “验收记录”: case -> result
    record = stage.split("## 验收记录", 1)[1]
    rows = dict(re.findall(r"^\| (W7-\d) \| ([^|]+?) \|", record, flags=re.M))
    return {
        "stage_status_line": stage.splitlines()[2],
        "conclusion": conclusion.group(1) if conclusion else None,
        "case_rows": rows,
        "checked_items": re.findall(r"^- \[x\] \*\*([^*]+)\*\*", stage, flags=re.M),
        "roadmap": {task: bool(re.search(rf"^- \[x\] \*\*{task} ", roadmap, flags=re.M)) for task in ("H19", "H20")},
        "task_service_doc": (REPO / "docs" / "task-service.md").is_file(),
        "exec_protocol_mentions_stop_file": "stop-file" in (REPO / "docs" / "exec-protocol.md").read_text(encoding="utf-8"),
    }


def probe_samples() -> dict:
    order = REPO / "examples" / "order-service"
    files = sorted(p.relative_to(order).as_posix() for p in order.rglob("*") if p.is_file() and "target" not in p.parts)
    registries = sorted(p.relative_to(REPO).as_posix() for p in REPO.rglob("workspaces*.json")
                        if ".venv" not in p.parts and "node_modules" not in p.parts and "target" not in p.parts)
    return {
        "pristine_sample": {"path": "examples/order-service", "files": len(files)},
        "isolated_copies_in_the_repository": [p.name for p in (REPO / "aicoder-server" / "samples").iterdir()
                                              if p.is_dir()] if (REPO / "aicoder-server" / "samples").is_dir() else [],
        "workspace_registries": registries,
    }


PROBES = {
    "toolchain": lambda tmp: probe_toolchain(),
    "worker": lambda tmp: probe_worker(tmp),
    "stop": lambda tmp: probe_stop(tmp),
    "server": lambda tmp: probe_server(),
    "ci": lambda tmp: probe_ci(),
    "docs": lambda tmp: probe_docs(),
    "samples": lambda tmp: probe_samples(),
}


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "baseline_probe_output.json"
    tmp = Path(tempfile.mkdtemp(prefix="aicoder-w7-probe-"))
    out: dict = {"probe": "W7 baseline probe", "head": _git_head()}
    try:
        for name, probe in PROBES.items():
            try:
                out[name] = probe(tmp)
                print(f"[{name}] ok", file=sys.stderr)
            except Exception as err:  # noqa: BLE001
                out[name] = {"probe_error": f"{type(err).__name__}: {err}"[:300]}
                print(f"[{name}] probe error: {type(err).__name__}: {err}", file=sys.stderr)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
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
