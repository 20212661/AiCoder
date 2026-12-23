"""W8 evidence generator — a clean directory, every release check, the demos twice (docs/stages/W8.md).

Run from the repo root with the dev venv (no API key needed; nothing here
calls a model):

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W8\\w8_evidence.py                 # everything
    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W8\\w8_evidence.py --only export,install
    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W8\\w8_evidence.py --only cases    # judge what was recorded

What it does, in order — each step is one real command, run in the clean
directory with the venv made there, and recorded under steps/:

  export     the working tree — tracked and untracked files, nothing ignored —
             into an empty directory outside the repository, with nothing of
             the dev machine's environments in it (W8-1).  The tree's git
             object id and a manifest digest are recorded, so the state that
             was verified can later be matched to a commit.
  install    a NEW virtual environment there (the system interpreter), pip
             install -e ".[dev]", npm ci; every version goes to environment.json
  backend    pytest with the real toolchains switched on (AICODER_REAL_TOOLS=1)
  tui        typecheck, tests, build
  java       the task service's tests (mvn test)
  benchmark  the three no-key commands (judge self-test, scripted reference,
             scripted false completions)
  demos      demos/run_demo.py all --rounds 2, then the negative case (W8-3)
  nokey      the real-model path without a key: exit 2, nothing ran
  scan       every file of the release and of this evidence for private paths,
             keys and stray logs (W8-4)
  cases      the five acceptance cases, judged from what the steps recorded

Masked as before (<repo>, <clean>, <home>, <tmp>, <python>, <sys-python>,
<user>, <host>, <jdk>, <maven>, <node-dir>); a file that would still contain
one is not written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W8 -> repo root
EXCLUDED = "docs/stages/evidence/W8"      # this evidence is no part of what is verified
STEPS = HERE / "steps"
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
KEY_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
)
#: A key-shaped string that says it is not one (``sk-test-e2e-fake-key`` in a
#: test) is not a leak.
PLACEHOLDER = re.compile(r"fake|test|example|your|placeholder|xxxx", re.IGNORECASE)


def key_like(text: str) -> list[str]:
    return [m.group(0) for p in KEY_PATTERNS for m in p.finditer(text) if not PLACEHOLDER.search(m.group(0))]
TEXT_SUFFIXES = {".py", ".md", ".txt", ".json", ".jsonl", ".toml", ".yml", ".yaml", ".ts", ".tsx", ".js",
                 ".java", ".xml", ".properties", ".bat", ".sh", ".cmd", ".diff", ".patch", ".log", ".cast",
                 ".csv", ".html", ".css", ".ini", ".cfg", ".lock", ".mvn", ".scss", ".snap", ""}


# ---------------------------------------------------------------------------
# masking
# ---------------------------------------------------------------------------


def maven() -> str:
    return shutil.which("mvn.cmd") or shutil.which("mvn") or "mvn"


def npm() -> str:
    """``npm`` is a ``.cmd`` on Windows: resolved first, no shell."""
    return shutil.which("npm") or "npm"


def _maven_home() -> str:
    proc = subprocess.run([maven(), "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = re.search(r"Maven home: (.+)", proc.stdout + proc.stderr)
    return found.group(1).strip() if found else ""


def _node_dir() -> str:
    found = shutil.which("node")
    return str(Path(found).parent) if found else ""


CLEAN = Path(tempfile.gettempdir()) / "aicoder-w8-clean"      # set again by main()
#: Everything that is not documentation: compared between the snapshot the
#: checks ran on and the tree after the records were filled in.
CODE_TOP_LEVEL = {"aicoder", "aicoder-tui", "aicoder-server", "demos", "examples", ".github", "scripts"}
CODE_ROOT_FILES = {"pyproject.toml", "run.py", "start-tui.bat", ".gitignore", ".pre-commit-config.yaml",
                   "benchmark_report.json"}


def private_pairs() -> list[tuple[str, str]]:
    home = str(Path.home())
    pairs = [
        (str(CLEAN), "<clean>"),
        (sys.executable, "<python>"),
        (str(Path(sys.executable).parent), "<venv>"),
        (str(Path(getattr(sys, "_base_executable", sys.executable)).parent), "<sys-python>"),
        (str(REPO), "<repo>"),
        (str(REPO.parent), "<projects>"),
        (home, "<home>"),
        (tempfile.gettempdir(), "<tmp>"),
        (os.environ.get("JAVA_HOME", ""), "<jdk>"),
        (_maven_home(), "<maven>"),
        (_node_dir(), "<node-dir>"),
        (os.environ.get("USERNAME") or os.environ.get("USER") or "", "<user>"),
        (os.environ.get("COMPUTERNAME", ""), "<host>"),
    ]
    return sorted((p for p in pairs if p[0] and len(p[0]) > 3), key=lambda p: -len(p[0]))


def _forms(raw: str) -> tuple[str, ...]:
    """The spellings one path takes in output: native, forward slashes, and
    JSON-escaped."""
    return raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")


def mask(text: str) -> str:
    """Paths are matched case-insensitively: tools on Windows print the same
    path as ``C:\\Users\\…`` and ``c:\\users\\…``."""
    for raw, token in private_pairs():
        for form in _forms(raw):
            text = re.sub(re.escape(form), token, text, flags=re.IGNORECASE)
    return text


def leaks(text: str) -> list[str]:
    low = text.lower()
    found = [raw for raw, token in private_pairs()
             if any(form.lower() in low for form in _forms(raw))]
    found += key_like(text)
    return found


def clean(obj):
    return json.loads(mask(json.dumps(obj, ensure_ascii=False, default=str)))


def save(relative: str, content) -> Path:
    path = HERE / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2, default=str) + "\n"
    text = mask(content).replace("\r\n", "\n")
    remaining = leaks(text)
    assert not remaining, f"{relative} would leak: {remaining!r}"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def remove_tree(path: Path) -> None:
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


def remask(*paths: Path) -> None:
    """Files a tool wrote itself (its own masking knows less than this
    script's): masked here, in place; one that would leak is refused."""
    for path in paths:
        files = [p for p in sorted(path.rglob("*")) if p.is_file()] if path.is_dir() else [path]
        for file in files:
            if file.suffix.lower() not in TEXT_SUFFIXES or file.stat().st_size > 20_000_000:
                continue
            try:
                text = file.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            masked = mask(text)
            remaining = leaks(masked)
            assert not remaining, f"{file} would leak: {remaining!r}"
            if masked != text:
                file.write_text(masked, encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# running one command
# ---------------------------------------------------------------------------


def plain_env(python_dir: Path | None = None, **extra) -> dict[str, str]:
    """The environment of a console that has nothing of the dev machine's
    set up: no key, no AICODER_* switch, the clean venv first on PATH, and —
    as the README asks on Windows — UTF-8 pipes."""
    env = {k: v for k, v in os.environ.items()
           if not k.endswith("_API_KEY") and not k.startswith("AICODER_") and k != "VIRTUAL_ENV"}
    if python_dir is not None:
        env["PATH"] = str(python_dir) + os.pathsep + env.get("PATH", "")
    # The machine's own settings file is not consulted: this path is never
    # created, so a key on the machine cannot leak into a clean-directory run.
    env["AICODER_CONFIG"] = str(CLEAN / "_no_settings.json")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def decode(data: bytes) -> str:
    return data.decode("utf-8", "replace") if isinstance(data, bytes) else (data or "")


def run(name: str, argv: list[str], cwd: Path, env: dict, *, timeout: float = 3600.0,
        stdin: str | None = None, keep: str = "steps") -> dict:
    """One command, for real; its output is kept (masked) under *keep*."""
    shown = mask(subprocess.list2cmdline([str(a) for a in argv]))
    started = time.monotonic()
    try:
        proc = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, timeout=timeout,
                              input=stdin.encode("utf-8") if stdin is not None else None)
        code, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as expired:
        code, out, err = None, expired.stdout or b"", expired.stderr or b""
    seconds = round(time.monotonic() - started, 1)
    text = ANSI.sub("", decode(out) + decode(err))
    save(f"{keep}/{name}.txt", text.replace("\r\n", "\n") + f"\nexit={code} seconds={seconds}\n")
    lines = [line for line in text.replace("\r\n", "\n").splitlines() if line.strip()]
    record = {"command": shown, "cwd": mask(str(cwd)), "exit_code": code, "seconds": seconds,
              "lines": len(lines), "output": f"{keep}/{name}.txt",
              "tail": [mask(line) for line in lines[-12:]]}
    save(f"steps/{name}.json", record)
    print(f"  [{name}] exit={code} {seconds}s  {shown[:110]}")
    return record


def summary_line(record: dict) -> str:
    for line in reversed(record["tail"]):
        if re.search(r"\d+ (passed|failed|error)", line):
            return line.strip()
    return record["tail"][-1] if record["tail"] else ""


def tool_version(argv: list[str], env: dict | None = None) -> str:
    try:
        proc = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=60, env=env)
        return mask((proc.stdout + proc.stderr).strip().splitlines()[0])
    except (OSError, IndexError, subprocess.SubprocessError):
        return "not found"


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


def listing(repo: Path) -> list[str]:
    """Tracked and untracked files of *repo*, nothing ignored, minus the W8 evidence."""
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z", "--", ".", f":(exclude){EXCLUDED}"],
                         cwd=str(repo), capture_output=True, check=True).stdout
    return sorted({p for p in out.decode("utf-8").split("\0") if p})


def manifest(files: list[str], base: Path) -> tuple[str, int]:
    """sha256 over every file's path and content: what identifies the state."""
    digest, total = hashlib.sha256(), 0
    for rel in files:
        data = (base / rel).read_bytes()
        digest.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
        total += len(data)
    return digest.hexdigest(), total


def tree_id(repo: Path) -> str:
    """The git tree of the working tree as it stands — tracked and untracked
    files, nothing ignored — computed in a temporary index, so neither the
    index nor any reference is touched.  After committing the same content,
    ``git rev-parse HEAD^{tree}`` gives the same id."""
    index = Path(tempfile.mkdtemp(prefix="w8-index-")) / "index"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))
    subprocess.run(["git", "add", "-A", "--", ".", f":(exclude){EXCLUDED}"], cwd=str(repo), env=env,
                   capture_output=True, check=True)
    out = subprocess.run(["git", "write-tree"], cwd=str(repo), env=env, capture_output=True, text=True, check=True)
    remove_tree(index.parent)
    return out.stdout.strip()


def export() -> dict:
    files = listing(REPO)
    # the directory is reused between runs for its venv: everything else goes
    for entry in CLEAN.iterdir():
        if entry.name != ".venv":
            remove_tree(entry)
    for rel in files:
        target = CLEAN / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, target)
    source, size = manifest(files, REPO)
    copied, _ = manifest(files, CLEAN)   # the same list, read back from the copy
    code = [p for p in files if p.split("/")[0] in CODE_TOP_LEVEL or p in CODE_ROOT_FILES]
    save("snapshot-files.txt", "\n".join(files) + "\n")   # what a later scan reads as "the release"
    record = clean({
        "files": len(files), "bytes": size, "manifest_sha256": source,
        "copied_manifest_sha256": copied, "copy_verified": source == copied,
        "code_manifest_sha256": manifest(code, REPO)[0], "code_files": len(code),
        "git_tree": tree_id(REPO), "head": subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(REPO),
                                                         capture_output=True, text=True).stdout.strip(),
        "excluded": EXCLUDED, "directory": str(CLEAN), "when": datetime.now().astimezone().isoformat(timespec="seconds"),
        "top_level": sorted({p.split("/")[0] for p in files}),
    })
    save("snapshot.json", record)
    print(f"  [export] {record['files']} files, {record['bytes']} bytes, tree {record['git_tree'][:12]}, copy verified={record['copy_verified']}")
    return record


# ---------------------------------------------------------------------------
# install: a new venv, the package, the TUI's dependencies
# ---------------------------------------------------------------------------


def install() -> dict:
    base_python = getattr(sys, "_base_executable", sys.executable)
    venv = CLEAN / ".venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    made_here = not python.exists()
    if made_here:
        run("install-venv", [base_python, "-m", "venv", str(venv)], CLEAN, plain_env(), timeout=600)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    env = plain_env(scripts)
    run("install-pip", [str(python), "-m", "pip", "install", "-e", f"{CLEAN}[dev]"], CLEAN, env, timeout=1800)
    run("install-pip-check", [str(python), "-m", "pip", "check"], CLEAN, env, timeout=300)
    run("install-npm-ci", [npm(), "ci"], CLEAN / "aicoder-tui", env, timeout=1800)
    freeze = subprocess.run([str(python), "-m", "pip", "freeze", "--all"], cwd=str(CLEAN), env=env,
                            capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    lines = [mask(line) for line in freeze.stdout.splitlines() if line.strip()]
    save("pip-freeze.txt", "\n".join(lines) + "\n")
    versions = {}
    for line in lines:
        if "==" in line:
            name, _, version = line.partition("==")
            versions[name] = version
    typescript = CLEAN / "aicoder-tui" / "node_modules" / "typescript" / "package.json"
    record = clean({
        "made_new_venv": made_here, "base_interpreter": mask(base_python),
        "platform": platform.platform(), "machine": platform.machine(),
        "python": tool_version([str(python), "--version"], env),
        "base_python_version": tool_version([base_python, "--version"], plain_env()),
        "pip": tool_version([str(python), "-m", "pip", "--version"], env),
        "pip_config": subprocess.run([str(python), "-m", "pip", "config", "list"], cwd=str(CLEAN), env=env,
                                     capture_output=True, encoding="utf-8", errors="replace").stdout.strip().splitlines(),
        "key_packages": {k: versions.get(k) for k in (
            "litellm", "langgraph", "langgraph-checkpoint-sqlite", "pydantic", "GitPython", "tree-sitter",
            "tree-sitter-languages", "networkx", "pytest", "ruff")},
        "packages": len(versions),
        "node": tool_version(["node", "--version"], env), "npm": tool_version([npm(), "--version"], env),
        "typescript": json.loads(typescript.read_text(encoding="utf-8"))["version"] if typescript.exists() else "not installed",
        "java": tool_version(["java", "-version"], env), "maven": tool_version([maven(), "-version"], env),
        "git": tool_version(["git", "--version"], env),
        "maven_wrapper": next((line.strip() for line in (CLEAN / "examples" / "order-service" / ".mvn" / "wrapper"
                                                          / "maven-wrapper.properties").read_text(encoding="utf-8").splitlines()
                               if line.startswith("distributionUrl")), ""),
        "api_keys_in_environment": sorted(k for k in env if k.endswith("_API_KEY")),
        "user_settings_file": (Path.home() / ".aicoder" / "settings.json").exists(),
    })
    save("environment.json", record)
    return record


# ---------------------------------------------------------------------------
# the release checks
# ---------------------------------------------------------------------------


def venv() -> tuple[Path, Path]:
    v = CLEAN / ".venv"
    return v / ("Scripts/python.exe" if os.name == "nt" else "bin/python"), v / ("Scripts" if os.name == "nt" else "bin")


def backend() -> dict:
    python, scripts = venv()
    record = run("backend-pytest", [str(python), "-m", "pytest", "-q", "-rs", "aicoder/tests"], CLEAN,
                 plain_env(scripts, AICODER_REAL_TOOLS="1"), timeout=5400)
    text = (HERE / record["output"]).read_text(encoding="utf-8")
    passed = re.search(r"(\d+) passed", text)
    skipped = re.findall(r"SKIPPED \[(\d+)\]: ([^\n]+)", text)
    return {"exit_code": record["exit_code"], "seconds": record["seconds"], "summary": summary_line(record),
            "passed": int(passed.group(1)) if passed else None,
            "failed": bool(re.search(r"\d+ (failed|error)", summary_line(record))),
            "skipped": [{"count": int(n), "reason": mask(reason)[:200]} for n, reason in skipped],
            "output": record["output"]}


def tui() -> dict:
    _, scripts = venv()
    env = plain_env(scripts)
    results = {name: run(f"tui-{name}", [npm(), "run", name], CLEAN / "aicoder-tui", env, timeout=1800)
               for name in ("typecheck", "test", "build")}
    tests = re.search(r"Tests\s+(\d+) passed", (HERE / results["test"]["output"]).read_text(encoding="utf-8"))
    return {"exit_codes": {k: v["exit_code"] for k, v in results.items()},
            "seconds": {k: v["seconds"] for k, v in results.items()},
            "tests": int(tests.group(1)) if tests else None, "outputs": {k: v["output"] for k, v in results.items()}}


def java() -> dict:
    _, scripts = venv()
    record = run("java-mvn-test", [maven(), "-B", "-f", "aicoder-server/pom.xml", "test"], CLEAN, plain_env(scripts),
                 timeout=3600)
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    suites = []
    for report in sorted((CLEAN / "aicoder-server" / "target" / "surefire-reports").glob("TEST-*.xml")):
        root = ElementTree.parse(report).getroot()
        # a class-level failure (@BeforeAll / @AfterAll) is a <testcase> with an
        # <error> child, and not every surefire version adds it to the suite's
        # attributes — so the children are counted too
        row = {"name": root.get("name"), "tests": len(root.findall("testcase")),
               "failures": len(root.findall("testcase/failure")), "errors": len(root.findall("testcase/error")),
               "skipped": len(root.findall("testcase/skipped")), "time": root.get("time")}
        suites.append(row)
        for k in counts:
            counts[k] += row[k]
    save("java-tests.json", suites)
    return {"exit_code": record["exit_code"], "seconds": record["seconds"], **counts, "suites": len(suites),
            "output": record["output"]}


def benchmark(run_them: bool = True) -> dict:
    """The three no-key commands.  The figures are read back from what the
    commands printed (steps/benchmark-*.txt), so ``run_them=False`` only
    collects what an earlier run left."""
    python, scripts = venv()
    env = plain_env(scripts)
    results = {name: load(f"benchmark-{name}") for name in ("selftest", "reference", "claim")}
    if run_them:
        for name, extra in (("selftest", ["--selftest", "--json", str(HERE / "steps" / "benchmark-selftest.report.json")]),
                            ("reference", ["--script", "--jobs", "4", "--expect", "pass",
                                           "--json", str(HERE / "steps" / "benchmark-reference.report.json")]),
                            ("claim", ["--script", "--claim", "--jobs", "4", "--expect", "fail",
                                       "--json", str(HERE / "steps" / "benchmark-claim.report.json")])):
            results[name] = run(f"benchmark-{name}", [str(python), "-m", "aicoder", "benchmark", *extra], CLEAN, env,
                                timeout=3600)
        remask(*(HERE / "steps" / f"benchmark-{name}.report.json" for name in results))
    out = {"exit_codes": {k: v.get("exit_code") for k, v in results.items()},
           "seconds": {k: v.get("seconds") for k, v in results.items()},
           "outputs": {k: v.get("output") for k, v in results.items()}, "figures": {}}
    for name in results:
        path = HERE / "steps" / f"benchmark-{name}.txt"
        if path.exists():
            out["figures"][name] = benchmark_figures(path.read_text(encoding="utf-8"))
    return clean(out)


def benchmark_figures(text: str) -> dict:
    """The summary block of a benchmark run, as printed."""
    def first(pattern: str, *groups: int) -> list:
        found = re.search(pattern, text)
        return [found.group(g) for g in groups] if found else []

    figures: dict = {"scripted_model_banner": "SCRIPTED MODEL" in text}
    selftest = first(r"(\d+) tasks, (\d+) bad samples", 1, 2)
    if selftest:
        figures["selftest"] = {"tasks": int(selftest[0]), "bad_samples": int(selftest[1]),
                               "verdict": first(r"\d+ tasks, \d+ bad samples — (.+)", 1)[:1]}
    slots = first(r"slots\s+(\d+)\s+started (\d+)\s+not run (\d+)", 1, 2, 3)
    if slots:
        figures.update(slots=int(slots[0]), started=int(slots[1]), not_run=int(slots[2]))
    for key, label in (("task_pass_rate", "task pass rate"), ("false_completion", "false completion"),
                       ("repair_success", "repair success")):
        rate = first(rf"{label}\s+([\d.]+)% \((\d+)/(\d+)\)", 1, 2, 3)
        figures[key] = {"percent": float(rate[0]), "numerator": int(rate[1]), "denominator": int(rate[2])} if rate \
            else "n/a (zero denominator)" if re.search(rf"{label}\s+n/a", text) else None
    calls = first(r"model calls\s+(\d+)\s+tool calls\s+(\d+)", 1, 2)
    if calls:
        figures.update(model_calls=int(calls[0]), tool_calls=int(calls[1]))
    tokens = first(r"tokens in/out\s+(\S+) / (\S+)\s+\((\w+)\)", 1, 2, 3)
    if tokens:
        figures.update(tokens_in=tokens[0], tokens_out=tokens[1], token_quality=tokens[2])
    figures["latency_median"] = first(r"latency median\s+(.+)", 1)[:1]
    figures["cost"] = first(r"cost\s+(.+)", 1)[:1]
    return figures


def demos() -> dict:
    python, scripts = venv()
    env = plain_env(scripts)
    first = run("demos-all", [str(python), "demos/run_demo.py", "all", "--rounds", "2", "--out", str(HERE / "demos" / "all")],
                CLEAN, env, timeout=3600)
    negative = run("demos-negative", [str(python), "demos/run_demo.py", "4", "--out", str(HERE / "demos" / "negative")],
                   CLEAN, env, timeout=3600)
    remask(HERE / "demos")
    out = {"exit_codes": {"all": first["exit_code"], "negative": negative["exit_code"]},
           "seconds": {"all": first["seconds"], "negative": negative["seconds"]}, "runs": collect_demos()}
    return out


def collect_demos() -> list[dict]:
    """The runs as the driver recorded them (demos/<group>/summary.json)."""
    runs = []
    for name in ("all", "negative"):
        path = HERE / "demos" / name / "summary.json"
        if not path.exists():
            continue
        for demo in json.loads(path.read_text(encoding="utf-8"))["demos"]:
            observed = demo["observed"]
            runs.append({
                "group": name, "demo": demo["demo"], "title": demo["title"], "passed": demo["passed"],
                "checks": len(demo["checks"]), "failed_checks": [c["name"] for c in demo["checks"] if not c["ok"]],
                "seconds": round(sum(v.get("seconds", 0) for v in observed.values() if isinstance(v, dict)), 1),
                "events": {k: v.get("events") for k, v in observed.items() if isinstance(v, dict) and "events" in v},
                # the order demos: the run's own status; demo 3: one per process
                "status": observed.get("status") or {k: v.get("status") for k, v in observed.items()
                                                     if isinstance(v, dict) and "status" in v},
                "exit_codes": {k: v.get("exit_code") for k, v in observed.items()
                               if isinstance(v, dict) and "exit_code" in v} or {"run": observed.get("exit_code")},
                "repair_rounds": observed.get("repair_rounds"),
                "project_tests": [t["status"] for t in observed.get("project_tests", [])],
                "external_judge": observed.get("external_judge", {}).get("passed"),
                "notes_after_resume": observed.get("process_2", {}).get("notes_txt_after_the_resume"),
            })
    return runs


def nokey() -> dict:
    """The real-model path on a machine without a key: nothing runs, exit 2."""
    python, scripts = venv()
    workspace = CLEAN / "_nokey"
    workspace.mkdir(exist_ok=True)
    record = run("nokey-exec", [str(python), "-m", "aicoder", "exec", "--json", "explain this codebase"], workspace,
                 plain_env(scripts), timeout=300)
    text = (HERE / record["output"]).read_text(encoding="utf-8")
    shutil.rmtree(workspace, ignore_errors=True)
    return {"exit_code": record["exit_code"], "said_no_key": "no API key configured" in text,
            "no_events": not re.search(r'^\{"schema_version"', text, re.M), "output": record["output"]}


# ---------------------------------------------------------------------------
# scan: nothing private in the release or in the evidence
# ---------------------------------------------------------------------------


def scan() -> dict:
    """The release is what was exported (snapshot-files.txt) — not the clean
    directory after the test suite ran in it, which holds the run-time files
    the suite leaves under .aicoder/ (all of them ignored by git)."""
    needles = {
        "user": (os.environ.get("USERNAME") or os.environ.get("USER") or "").lower(),
        "home": str(Path.home()).replace("\\", "/").lower(),
        "projects": str(REPO.parent).replace("\\", "/").lower(),
        "repo": str(REPO).replace("\\", "/").lower(),
        "clean": str(CLEAN).replace("\\", "/").lower(),
        "host": (os.environ.get("COMPUTERNAME") or "").lower(),
    }
    hits: list[dict] = []
    stray: list[str] = []
    scanned = 0
    targets: list[tuple[Path, str]] = []
    listing_file = HERE / "snapshot-files.txt"
    if listing_file.exists():
        targets += [(CLEAN / rel, f"release:{rel}") for rel in listing_file.read_text(encoding="utf-8").splitlines() if rel]
    targets += [(p, f"evidence:{p.relative_to(HERE).as_posix()}") for p in sorted(HERE.rglob("*"))
                if p.is_file() and ".venv" not in p.parts and "node_modules" not in p.parts]
    for path, where in targets:
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES or path.stat().st_size > 5_000_000:
            continue
        scanned += 1
        rel = where.split(":", 1)[1]
        # a log or a session file has no business in a release — unless it is a
        # stage's archived evidence under docs/, or a test fixture
        if where.startswith("release:") and not rel.startswith("docs/") and "fixtures" not in path.parts and (
                path.suffix.lower() in (".log", ".jsonl") or ".aicoder" in path.parts
                or path.name.startswith(".env") or "secret" in path.name.lower()
                or "credentials" in path.name.lower()):
            stray.append(rel)
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
        except (UnicodeDecodeError, OSError):
            continue
        low = text.lower().replace("\\\\", "/").replace("\\", "/")
        for name, needle in needles.items():
            if needle and len(needle) > 3 and needle in low and name != "user" or (
                    name == "user" and needle and re.search(rf"[\\/]({re.escape(needle)})[\\/]", low)):
                hits.append({"where": where, "needle": name})
                break
        if key_like(text):
            hits.append({"where": where, "needle": "key-like string"})
    return clean({"scanned_files": scanned, "hits": hits, "stray_logs_or_config_in_release": stray,
                  "release_files": sum(1 for p, w in targets if w.startswith("release:")),
                  "needles": sorted(needles)})


# ---------------------------------------------------------------------------
# resume evidence: every path and test the table names must exist
# ---------------------------------------------------------------------------


def resume_evidence() -> dict:
    doc = REPO / "docs" / "resume-evidence.md"
    text = doc.read_text(encoding="utf-8")
    paths = sorted(set(re.findall(r"`((?:aicoder|examples|demos|aicoder-server|aicoder-tui|docs)/[^`\s]+?)`", text)))
    tests = sorted(set(re.findall(r"`((?:aicoder|aicoder-server)/[^`\s:]+?\.(?:py|java))::([^`]+?)`", text)))
    missing = []
    checked = 0
    for path in paths:
        target = path.split("::")[0].split("#")[0]
        # the W8 evidence is produced by this very run: named, not judged here
        if target.startswith(EXCLUDED):
            continue
        checked += 1
        if not (REPO / target).exists():
            missing.append(path)
    for file, test in tests:
        checked += 1
        source = REPO / file
        # the test's own name: after the last "::", without a parametrisation
        name = test.split("::")[-1].split("[")[0].strip()
        if not source.exists() or name not in source.read_text(encoding="utf-8", errors="replace"):
            missing.append(f"{file}::{test}")
    section = text.split("## 负面案例", 1)
    parts = ["触发条件", "系统响应", "仍有的限制", "下一步"] if len(section) > 1 else []
    return clean({
        "document": "docs/resume-evidence.md", "paths_and_tests_checked": checked, "missing": missing,
        "negative_case_section": bool(len(section) > 1),
        "negative_case_parts": {part: (part in section[1]) for part in parts} if len(section) > 1 else {},
        "no_improvement_claim": not re.search(r"(提升|提高|improv\w*)[^。\n]{0,12}\d+\s*%", text),
        "claims": len(re.findall(r"^\| *C\d+", text, re.M)),
    })


# ---------------------------------------------------------------------------
# the five cases
# ---------------------------------------------------------------------------


def load(name: str) -> dict:
    """What ``run()`` recorded for one command: steps/<name>.json."""
    path = HERE / "steps" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def load_result(name: str) -> dict:
    """What a step returned: steps/<name>.result.json."""
    path = HERE / "steps" / f"{name}.result.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def cases(results: dict) -> dict:
    """The five cases, from what the steps recorded — in this invocation, or
    in an earlier one (steps/<name>.result.json)."""
    def step(*names: str) -> dict:
        for name in names:
            value = results.get(name) or load_result(name)
            if value:
                return value
        return {}

    environment = json.loads((HERE / "environment.json").read_text(encoding="utf-8")) if (HERE / "environment.json").exists() else {}
    snapshot = json.loads((HERE / "snapshot.json").read_text(encoding="utf-8")) if (HERE / "snapshot.json").exists() else {}
    install_steps = {k: load(k) for k in ("install-venv", "install-pip", "install-pip-check", "install-npm-ci")}
    backend_, tui_, java_, demos_, scan_, resume, nokey_ = (step(k) for k in (
        "backend", "tui", "java", "demos", "scan", "resume_evidence", "nokey"))
    demos_ = step("demos_collect", "demos")
    benchmark_ = step("benchmark_collect", "benchmark")
    verdicts = {}

    def case(key: str, ok: bool, conditions: dict, **extra) -> None:
        verdicts[key] = {"result": "通过" if ok else "未通过", "conditions": conditions, **clean(extra)}

    demo3 = [r for r in demos_.get("runs", []) if r["demo"] == "3"]
    case("W8-1",
         all(s.get("exit_code") == 0 for s in install_steps.values()) and len(demo3) == 2 and all(r["passed"] for r in demo3)
         and not environment.get("api_keys_in_environment") and nokey_.get("exit_code") == 2 and nokey_.get("said_no_key"),
         {"按 README 在干净目录安装": {k: v.get("exit_code") for k, v in install_steps.items()},
          "验证的工作区": {k: snapshot.get(k) for k in ("git_tree", "head", "files", "copy_verified")},
          "新建的虚拟环境": environment.get("made_new_venv"), "演示不需要 API Key（环境里没有任何 *_API_KEY）": not environment.get("api_keys_in_environment"),
          "没有 ~/.aicoder/settings.json": not environment.get("user_settings_file"),
          "真实模型路径在没有密钥时明确说明、什么都没跑": {"exit": nokey_.get("exit_code"), "said": nokey_.get("said_no_key"), "no_events": nokey_.get("no_events")},
          "已测操作系统": environment.get("platform")},
         release_scope=RELEASE_SCOPE)
    skipped = backend_.get("skipped", [])
    benchmark_codes = benchmark_.get("exit_codes", {})
    case("W8-2",
         backend_.get("exit_code") == 0 and not backend_.get("failed") and not skipped
         and all(code == 0 for code in tui_.get("exit_codes", {}).values()) and len(tui_.get("exit_codes", {})) == 3
         and java_.get("exit_code") == 0 and java_.get("failures") == 0 and java_.get("errors") == 0
         and len(benchmark_codes) == 3 and all(code == 0 for code in benchmark_codes.values()),
         {"后端测试（含真实工具链）": {"summary": backend_.get("summary"), "exit": backend_.get("exit_code"), "seconds": backend_.get("seconds")},
          "跳过的用例及原因": skipped or "无",
          "TUI typecheck / test / build": {"exit": tui_.get("exit_codes"), "tests": tui_.get("tests"), "seconds": tui_.get("seconds")},
          "Java 任务服务测试": {"tests": java_.get("tests"), "failures": java_.get("failures"), "errors": java_.get("errors"),
                            "skipped": java_.get("skipped"), "exit": java_.get("exit_code"), "seconds": java_.get("seconds")},
          "评测的三条无密钥命令": {"exit": benchmark_codes, "figures": benchmark_.get("figures")}},
         release_scope=RELEASE_SCOPE)
    runs = demos_.get("runs", [])
    by_demo = {}
    for r in runs:
        by_demo.setdefault(r["demo"], []).append(r)
    two_rounds = {d: len(rs) for d, rs in by_demo.items() if d in ("1", "2", "3")}
    case("W8-3",
         two_rounds == {"1": 2, "2": 2, "3": 2} and all(r["passed"] for r in runs),
         {"每段从干净样例连续两轮": two_rounds,
          "各轮结论": [{k: r[k] for k in ("group", "demo", "passed", "checks", "failed_checks", "status", "exit_codes", "repair_rounds", "project_tests", "external_judge")} for r in runs],
          "冲突演示以保护用户修改为成功": [r["notes_after_resume"] for r in demo3]},
         release_scope=RELEASE_SCOPE)
    resume_ok = bool(resume) and not resume.get("missing") and resume.get("negative_case_section") \
        and all(resume.get("negative_case_parts", {"x": False}).values()) and resume.get("no_improvement_claim")
    negative = [r for r in runs if r["demo"] == "4"]
    case("W8-4",
         bool(scan_) and not scan_.get("hits") and not scan_.get("stray_logs_or_config_in_release") and resume_ok,
         {"扫描的文件数": scan_.get("scanned_files"), "私有路径 / 密钥命中": scan_.get("hits"),
          "发布内容里的日志、会话、密钥文件": scan_.get("stray_logs_or_config_in_release"),
          "简历证据表里引用的代码位置和测试都存在": {"checked": resume.get("paths_and_tests_checked"), "missing": resume.get("missing")},
          "没有未经复测的提升数字": resume.get("no_improvement_claim"), "主张条数": resume.get("claims")},
         release_scope=RELEASE_SCOPE)
    case("W8-5",
         resume_ok and len(negative) == 1 and negative[0]["passed"] and negative[0]["status"] == "failed",
         {"负面案例的四个部分": resume.get("negative_case_parts"),
          "可离线复现": {k: negative[0][k] for k in ("passed", "checks", "status", "repair_rounds", "project_tests", "external_judge")} if negative else None},
         release_scope=RELEASE_SCOPE)
    for key, value in verdicts.items():
        save(f"cases/{key}.json", value)
    return verdicts


RELEASE_SCOPE = {
    "in": ["Python 后端与 CLI（含 aicoder exec、脚本模型、评测的判定器自测与无密钥回归）", "TUI（aicoder-tui）",
           "Java 任务服务（aicoder-server，单机、只接受登记的本地样例）"],
    "out": ["真实模型的评测与 A/B 实验（H18）：未运行，没有任何数字",
            "真实模型的评测与通过率：本阶段只做过一次冒烟（一次调用成功返回），不是评测",
            "Linux / macOS：本机只在 Windows 11 上验证过"],
}


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    global CLEAN
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--clean", help=f"the clean directory (default {CLEAN})")
    parser.add_argument("--only", default="", help="comma-separated steps; default: all")
    parser.add_argument("--no-export", action="store_true", help="keep what is in the clean directory (for a re-judge)")
    parser.add_argument("--fresh-venv", action="store_true", help="delete the clean directory's venv before installing")
    args = parser.parse_args()
    CLEAN = Path(args.clean).resolve() if args.clean else CLEAN
    CLEAN.mkdir(parents=True, exist_ok=True)
    if args.fresh_venv and (CLEAN / ".venv").exists():
        print("--- fresh venv")
        remove_tree(CLEAN / ".venv")
    wanted = [s for s in args.only.split(",") if s] or ["export", "install", "backend", "tui", "java", "benchmark",
                                                        "demos", "nokey", "scan", "resume_evidence", "cases"]
    if "cases" not in wanted:
        wanted.append("cases")
    results: dict = {}
    functions = {"export": export, "install": install, "backend": backend, "tui": tui, "java": java, "benchmark": benchmark,
                 "demos": demos, "demos_collect": lambda: {"runs": collect_demos(), **{
                     k: v for k, v in load_result("demos").items() if k != "runs"}},
                 "benchmark_collect": lambda: benchmark(run_them=False), "nokey": nokey, "scan": scan,
                 "resume_evidence": resume_evidence}
    for name in wanted:
        if name == "export" and args.no_export:
            continue
        if name == "cases":
            verdicts = cases(results)
            results["cases"] = verdicts
            for key, value in verdicts.items():
                print(f"  {key}: {value['result']}")
            save("cases/summary.json", {"cases": verdicts, "when": datetime.now().astimezone().isoformat(timespec="seconds")})
            continue
        print(f"--- {name}")
        try:
            results[name] = functions[name]()
            save(f"steps/{name}.result.json", results[name])
        except Exception as err:  # noqa: BLE001 - a step that fails is recorded, the others still run
            results[name] = {"error": f"{type(err).__name__}: {err}"}
            save(f"steps/{name}.result.json", results[name])
            print(f"  [{name}] {results[name]['error']}")
    ok = all(v["result"] == "通过" for v in results.get("cases", {}).values()) if "cases" in results else None
    print("all cases pass" if ok else "see cases/summary.json")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
