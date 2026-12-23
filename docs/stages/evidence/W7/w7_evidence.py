"""W7 evidence generator — the acceptance cases W7-1 … W7-5 (docs/stages/W7.md).

Run from the repo root with the dev venv (no API key needed; nothing here
calls a model):

    .venv\\Scripts\\python.exe docs\\stages\\evidence\\W7\\w7_evidence.py

Everything comes from a real service process — ``java -jar aicoder-server.jar``,
built here and started in a directory outside the repository — driven over
HTTP by this script.  The workers are real ``aicoder exec --json`` processes
with the scripted model, each in a copy of its own of the trusted samples
(``samples.py``).  For every case the pass conditions of the stage table are
evaluated against the responses, the files, the process table and the
service's own log, and saved next to what they were computed from.  Nothing
accepts "a method ran".

    cases/W7-1.json   ten identical requests at once, then the same key with
                      other content
    cases/W7-2.json   two samples at the same time; a full queue; paths that
                      are not registered
    cases/W7-3.json   disconnect after the third event, reconnect with the
                      last sequence number   (sse/ holds both connections)
    cases/W7-4.json   cancel queued / running / a worker that will not stop;
                      the late success, which can only be injected inside the
                      service — that is what the Java tests do (java-tests.json)
    cases/W7-5.json   a worker killed from outside, a worker that crashes, and
                      the service killed and restarted (both service logs kept)
    api/              what the four endpoints answered, as requested
    timeline/         the life of two tasks as recorded, and the diagrams
    java-tests.json   the test suite of aicoder-server, test by test

Masking as in W5 and W6 (<repo>, <home>, <tmp>, <python>, <user>, <sys-python>,
<host>), here also <jdk> and <maven>.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]  # docs/stages/evidence/W7 -> repo root
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
os.chdir(REPO)

import samples as S  # noqa: E402  (the isolated sample copies and the registry)
from aicoder.tests import w5_harness as w  # noqa: E402  (masking)

SERVER = REPO / "aicoder-server"
JAR = SERVER / "target" / "aicoder-server-0.1.0.jar"
#: The service's cancel grace.  The slow sample pauses for 4 s, the hold sample for 20 s.
GRACE_SECONDS = 8


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------


def maven() -> str:
    return shutil.which("mvn.cmd") or shutil.which("mvn") or "mvn"


def _maven_home() -> str:
    proc = subprocess.run([maven(), "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = re.search(r"Maven home: (.+)", proc.stdout + proc.stderr)
    return found.group(1).strip() if found else ""


EXTRA_PAIRS = [(raw, token) for raw, token in ((os.environ.get("JAVA_HOME", ""), "<jdk>"), (_maven_home(), "<maven>"))
               if raw and len(raw) > 3]


def mask(text: str) -> str:
    text = w.mask(text)
    for raw, token in EXTRA_PAIRS:
        for form in (raw, raw.replace("\\", "/")):
            text = text.replace(form, token)
    return text


def clean(obj):
    return json.loads(mask(json.dumps(obj, ensure_ascii=False, default=str)))


def private_pairs():
    return w.private_pairs() + EXTRA_PAIRS


def save(relative: str, content) -> None:
    path = HERE / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2, default=str) + "\n"
    text = mask(content)
    leaks = [raw for raw, _token in private_pairs() if raw in text]
    assert not leaks, f"evidence would leak private paths: {leaks!r}"
    path.write_text(text, encoding="utf-8", newline="\n")


def digest(path: Path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).is_file() else None


def text_of(path: Path):
    """A file's text; a worker on Windows writes CRLF, the scripts say LF."""
    return Path(path).read_text(encoding="utf-8").replace("\r\n", "\n") if Path(path).is_file() else None


def workspace_files(directory: Path) -> dict:
    """name -> digest for everything a task could have written in a workspace."""
    return {p.relative_to(directory).as_posix(): digest(p) for p in sorted(Path(directory).rglob("*"))
            if p.is_file() and ".aicoder" not in p.parts and "__pycache__" not in p.parts}


def now() -> datetime:
    return datetime.now().astimezone()


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def ms(start: datetime, moment: datetime) -> int:
    return round((moment - start).total_seconds() * 1000)


# ---------------------------------------------------------------------------
# the process table
# ---------------------------------------------------------------------------


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True,
                             text=True, errors="replace").stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def kill_tree(pid: int) -> str:
    """What an operator would do: end the process and everything it started."""
    if os.name == "nt":
        proc = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        said = (proc.stdout + proc.stderr).decode("gbk", "replace").strip().splitlines()
        return f"taskkill /PID <pid> /T /F -> exit {proc.returncode}: {said[0][:120] if said else ''}"
    os.kill(pid, signal.SIGKILL)
    return "kill -9 <pid>"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---------------------------------------------------------------------------
# the service process and a client
# ---------------------------------------------------------------------------


class Service:
    """The real thing: the packaged jar as a child process.  ``start`` again on
    the same object reuses the port and the database — that is a restart."""

    def __init__(self, run_dir: Path, registry: Path):
        self.run_dir = run_dir
        self.registry = registry
        self.data = run_dir / "data"
        self.port = free_port()
        self.process = None
        self.log = None
        self.logs: dict[int, Path] = {}

    def start(self) -> "Service":
        self.generation = getattr(self, "generation", 0) + 1
        self.data.mkdir(parents=True, exist_ok=True)
        log_path = self.run_dir / f"service-{self.generation}.log"
        self.logs[self.generation] = log_path
        self.log = open(log_path, "wb")
        database = "jdbc:h2:file:" + (self.data / "db").as_posix() + ";AUTO_SERVER=FALSE;WRITE_DELAY=0"
        argv = [
            shutil.which("java"), "-jar", str(JAR),
            f"--server.port={self.port}", "--server.address=127.0.0.1",
            f"--spring.datasource.url={database}",
            f"--aicoder.server.registry={self.registry}",
            f"--aicoder.server.data-dir={self.data}",
            "--aicoder.server.concurrency=2", "--aicoder.server.queue-capacity=1",
            f"--aicoder.server.cancel-grace-seconds={GRACE_SECONDS}",
            "--aicoder.server.drain-timeout-seconds=2",
            f"--aicoder.server.python={sys.executable}",
            f"--aicoder.server.package-root={REPO}",
            "--spring.main.banner-mode=off", "--logging.level.root=WARN",
            "--logging.level.com.aicoder.server=INFO",
        ]
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != "AICODER_FAULT"}
        self.process = subprocess.Popen(argv, cwd=str(self.run_dir), stdout=self.log, stderr=subprocess.STDOUT,
                                        env=env)
        client = Client(self.port)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"service #{self.generation} exited with {self.process.returncode}: "
                                   f"{log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}")
            try:
                if client.call("GET", "/health", timeout=5).status == 200:
                    return self
            except (OSError, urllib.error.URLError, http.client.HTTPException):
                pass
            time.sleep(0.2)
        raise RuntimeError(f"service #{self.generation} did not answer /health in two minutes")

    def log_text(self, generation: int | None = None) -> str:
        if self.log is not None:
            self.log.flush()
        return self.logs[generation or self.generation].read_text(encoding="utf-8", errors="replace")

    def worker_starts(self, task_id: str | None = None) -> int:
        """How many workers the service started — for one task, or altogether."""
        return sum(1 for line in self.log_text().splitlines()
                   if "starting worker" in line and (task_id is None or task_id in line))

    def kill(self) -> int:
        """A crash: nothing of the service gets to run."""
        self.process.kill()
        code = self.process.wait(timeout=30)
        self.log.close()
        self.log = None
        return code


class Answer:
    def __init__(self, status: int, headers, body, raw: str):
        self.status = status
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.body = body
        self.raw = raw

    def as_record(self):
        return {"status": self.status,
                "headers": {k: v for k, v in self.headers.items()
                            if k in ("content-type", "location", "idempotent-replay")},
                "body": self.body}


class Client:
    def __init__(self, port: int):
        self.port = port

    def call(self, method: str, path: str, body=None, headers=None, timeout: float = 120) -> Answer:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status, head, raw = response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            status, head, raw = error.code, dict(error.headers), error.read()
        text = raw.decode("utf-8", "replace")
        return Answer(status, head, json.loads(text) if text.strip() else None, text)

    def task(self, task_id: str) -> dict:
        return self.call("GET", f"/tasks/{task_id}").body

    def create(self, workspace: str, key: str, goal: str | None = None) -> Answer:
        return self.call("POST", "/tasks", {"workspace": workspace, "goal": goal or S.GOALS[workspace],
                                            "idempotencyKey": key})

    def wait_until(self, task_id: str, condition, timeout: float = 120) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = self.task(task_id)
            if condition(task):
                return task
            time.sleep(0.05)
        raise TimeoutError(f"task {task_id} did not reach the expected state in {timeout}s: {self.task(task_id)}")

    def running(self, task_id: str) -> dict:
        return self.wait_until(task_id, lambda task: task["status"] == "running", timeout=30)

    def terminal(self, task_id: str, timeout: float = 180) -> dict:
        return self.wait_until(task_id, lambda task: task["terminal"], timeout)

    def replay(self, task_id: str) -> list[dict]:
        """Every event of a task, as the service sends it: the database sequence."""
        stream = Sse(self, f"/tasks/{task_id}/events")
        events = stream.read_to_end()
        stream.close()
        return events


class Sse:
    """A subscriber: reads the stream until told to stop, and remembers the wire."""

    def __init__(self, client: Client, path: str, last_event_id: str | None = None):
        self.connection = http.client.HTTPConnection("127.0.0.1", client.port, timeout=60)
        headers = {"Accept": "text/event-stream"}
        if last_event_id is not None:
            headers["Last-Event-ID"] = str(last_event_id)
        self.connection.request("GET", path, headers=headers)
        self.response = self.connection.getresponse()
        self.status = self.response.status
        self.content_type = self.response.getheader("Content-Type")
        self.wire: list[str] = []
        self.events: list[dict] = []
        self.opened = time.monotonic()
        self.opened_at = now()

    def _line(self, timeout: float) -> str | None:
        self.connection.sock.settimeout(timeout)
        line = self.response.readline()
        if not line:
            return None
        text = line.decode("utf-8", "replace").rstrip("\r\n")
        self.wire.append(text)
        return text

    def next_event(self, timeout: float = 60.0) -> dict | None:
        frame: dict = {}
        try:
            while True:
                text = self._line(timeout)
                if text is None:
                    return None  # the stream ended
                if text == "":
                    if frame:
                        data = json.loads("\n".join(frame["data"]))
                        elapsed = round((time.monotonic() - self.opened) * 1000)
                        event = {"id": frame.get("id"), "event": frame.get("event"), "seq": data["seq"],
                                 "kind": data["kind"], "run_id": data["run_id"], "received_ms": elapsed,
                                 "received_at": (self.opened_at + timedelta(milliseconds=elapsed)).isoformat(
                                     timespec="milliseconds"),
                                 "data": data}
                        self.events.append(event)
                        return event
                    continue
                if text.startswith(":"):
                    continue
                name, _, value = text.partition(":")
                value = value[1:] if value.startswith(" ") else value
                if name in ("id", "event"):
                    frame[name] = value
                elif name == "data":
                    frame.setdefault("data", []).append(value)
        except socket.timeout:
            return None

    def read_to_end(self, timeout: float = 90.0) -> list[dict]:
        while self.next_event(timeout) is not None:
            pass
        return self.events

    def close(self) -> None:
        """The line drops: no more reading, the socket is closed at once."""
        try:
            self.connection.sock.close()
        except OSError:
            pass
        self.connection.close()


class StopFileWatch(threading.Thread):
    """When the service's stop file for a task appears and disappears (10 ms)."""

    def __init__(self, path: Path):
        super().__init__(daemon=True)
        self.path = path
        self.first_seen = None
        self.last_seen = None
        self.stopped = threading.Event()

    def run(self) -> None:
        while not self.stopped.is_set():
            if self.path.exists():
                moment = now().isoformat(timespec="milliseconds")
                self.first_seen = self.first_seen or moment
                self.last_seen = moment
            self.stopped.wait(0.01)

    def stop(self) -> None:
        self.stopped.set()


def compact(task: dict) -> dict:
    """The part of a task view the evidence talks about."""
    keys = ("id", "workspace", "status", "terminal", "finishReason", "version", "runId", "workerPid", "exitCode",
            "eventCount", "lastSeq", "lastEventKind", "lateEventsDropped", "lastLateEvent", "reason", "createdAt",
            "startedAt", "finishedAt")
    return {key: task.get(key) for key in keys}


def brief(events: list[dict]) -> list[dict]:
    return [{"seq": e["seq"], "kind": e["kind"], "received_ms": e["received_ms"], "received_at": e["received_at"]}
            for e in events]


def api_record(name: str, request: dict, answer: Answer) -> None:
    save(f"api/{name}.json", {"request": request, "response": answer.as_record()})


def excerpt(log: str, task_ids) -> list[str]:
    """The service's own lines about these tasks, without the timestamp."""
    return [line.split(" ", 1)[-1] for line in log.splitlines() if any(task_id in line for task_id in task_ids)]


def copy_of(env: dict, name: str) -> Path:
    return env["copies"] / name


def stable_after(client: Client, task: dict, directory: Path, seconds: float, files_before: dict) -> dict:
    """Is everything still the same a few seconds after the task ended?"""
    time.sleep(seconds)
    later = client.task(task["id"])
    return {"files_unchanged": workspace_files(directory) == files_before,
            "version_unchanged": later["version"] == task["version"],
            "event_count_unchanged": later["eventCount"] == task["eventCount"],
            "status": later["status"]}


# ---------------------------------------------------------------------------
# W7-1  one key, one task, one worker
# ---------------------------------------------------------------------------


def w7_1(client: Client, env: dict) -> dict:
    out: dict = {"how": "10 个同幂等键同内容的请求同时到达（线程池 + 栅栏），再用同一个键提交不同的内容"}
    barrier = threading.Barrier(10)

    def fire():
        barrier.wait()
        return client.create("divider-a", "demo-42")

    with ThreadPoolExecutor(10) as pool:
        answers = [future.result() for future in [pool.submit(fire) for _ in range(10)]]
    ids = sorted({answer.body["id"] for answer in answers if answer.status in (200, 201)})
    counts = {status: sum(1 for answer in answers if answer.status == status) for status in (201, 200, 429, 409)}
    out["ten_identical_requests"] = {
        "status_codes": {str(status): count for status, count in counts.items()},
        "replay_header_on_every_200": all(answer.headers.get("idempotent-replay") == "true"
                                          for answer in answers if answer.status == 200),
        "distinct_task_ids": len(ids),
    }
    body = {"workspace": "divider-a", "goal": S.GOAL_A, "idempotencyKey": "demo-42"}
    api_record("create-201", {"method": "POST", "path": "/tasks", "body": body},
               next(answer for answer in answers if answer.status == 201))
    api_record("create-200-replay", {"method": "POST", "path": "/tasks", "body": body},
               next(answer for answer in answers if answer.status == 200))
    task_id = ids[0]
    task = client.terminal(task_id)
    api_record("get-200-terminal", {"method": "GET", "path": f"/tasks/{task_id}"}, client.call("GET", f"/tasks/{task_id}"))
    events = client.replay(task_id)
    out["the_one_task"] = compact(task)
    out["one_task"] = {
        "status": task["status"], "finish_reason": task["finishReason"], "exit_code": task["exitCode"],
        "run_started_events": sum(1 for e in events if e["kind"] == "run_started"),
        "distinct_run_ids": len({e["run_id"] for e in events}),
        "events_in_the_stream": len(events), "event_count_field": task["eventCount"],
        "divider_py": text_of(copy_of(env, "divider-a") / "divider.py"),
        "digest_reported": task["result"]["changed_files"].get("divider.py"),
        "digest_on_disk": digest(copy_of(env, "divider-a") / "divider.py"),
    }

    other = client.call("POST", "/tasks", {"workspace": "divider-a", "goal": "把 divide 改成返回 None",
                                           "idempotencyKey": "demo-42"})
    api_record("create-409-conflict", {"method": "POST", "path": "/tasks",
                                       "body": {"workspace": "divider-a", "goal": "把 divide 改成返回 None",
                                                "idempotencyKey": "demo-42"}}, other)
    again = client.create("divider-a", "demo-42")
    out["same_key_other_content"] = {
        "status": other.status, "error": other.body.get("error"), "details": other.body.get("details"),
        "made_a_task": "id" in other.body,
    }
    out["the_original_request_again"] = {"status": again.status, "same_task": again.body["id"] == task_id}
    api_record("get-404", {"method": "GET", "path": "/tasks/no-such-task"}, client.call("GET", "/tasks/no-such-task"))
    out["task_ids"] = [task_id]
    out["pass_conditions"] = {
        "ten_identical_requests_name_one_task": len(ids) == 1 and counts == {201: 1, 200: 9, 429: 0, 409: 0},
        "created_once_the_other_nine_are_replays": counts[201] == 1 and counts[200] == 9
        and out["ten_identical_requests"]["replay_header_on_every_200"],
        "one_worker_ran": out["one_task"]["run_started_events"] == 1 and out["one_task"]["distinct_run_ids"] == 1
        and out["one_task"]["status"] == "succeeded" and out["one_task"]["digest_reported"]
        == out["one_task"]["digest_on_disk"],
        "the_same_key_with_other_content_is_a_conflict": other.status == 409
        and out["same_key_other_content"]["error"] == "idempotency_key_conflict"
        and out["same_key_other_content"]["details"]["taskId"] == task_id
        and not out["same_key_other_content"]["made_a_task"] and out["the_original_request_again"]["same_task"],
    }
    return clean(out)


# ---------------------------------------------------------------------------
# W7-2  two samples at once; a full queue; unregistered paths
# ---------------------------------------------------------------------------


def w7_2(client: Client, service: Service, env: dict) -> dict:
    out: dict = {"how": "两个样例同时提交（并发 2）；两个在跑、一个在等时提交第四个；再提交四个未登记的路径"}
    ids: list[str] = []

    # -- two samples at the same time -----------------------------------------
    with ThreadPoolExecutor(2) as pool:
        answers = [future.result() for future in (pool.submit(client.create, "iso-a", "iso-a"),
                                                  pool.submit(client.create, "iso-b", "iso-b"))]
    ids += [answer.body["id"] for answer in answers]
    out["created"] = [{"status": answer.status, "location": answer.headers.get("location")} for answer in answers]
    a, b = (client.terminal(task_id) for task_id in ids)
    events_a, events_b = client.replay(a["id"]), client.replay(b["id"])
    run_a, run_b = a["runId"], b["runId"]
    out["two_samples"] = {
        "a": {**compact(a), "goal": S.GOAL_A, "divider_py": text_of(copy_of(env, "iso-a") / "divider.py")},
        "b": {**compact(b), "goal": S.GOAL_B, "divider_py": text_of(copy_of(env, "iso-b") / "divider.py")},
        "ran_at_the_same_time": when(a["startedAt"]) < when(b["finishedAt"])
        and when(b["startedAt"]) < when(a["finishedAt"]),
        "digest_reported_by_a": a["result"]["changed_files"].get("divider.py"),
        "digest_reported_by_b": b["result"]["changed_files"].get("divider.py"),
        "digest_of_a_file": digest(copy_of(env, "iso-a") / "divider.py"),
        "digest_of_b_file": digest(copy_of(env, "iso-b") / "divider.py"),
        "run_ids_in_a_stream": sorted({e["run_id"] for e in events_a}),
        "run_ids_in_b_stream": sorted({e["run_id"] for e in events_b}),
        "events_of_a_mentioning_b": sum(1 for e in events_a if run_b in json.dumps(e["data"])),
        "events_of_b_mentioning_a": sum(1 for e in events_b if run_a in json.dumps(e["data"])),
        "files_in_a": sorted(workspace_files(copy_of(env, "iso-a"))),
        "files_in_b": sorted(workspace_files(copy_of(env, "iso-b"))),
    }

    # -- the queue: two running, one waiting, the fourth is refused -----------
    fills = [client.create(name, f"fill-{name}").body["id"] for name in ("fill-1", "fill-2", "fill-3")]
    ids += fills
    for task_id in fills[:2]:
        client.running(task_id)
    refused = client.create("overflow-target", "overflow")
    api_record("create-429-queue-full", {"method": "POST", "path": "/tasks",
                                         "body": {"workspace": "overflow-target", "goal": S.GOALS["overflow-target"],
                                                  "idempotencyKey": "overflow"}}, refused)
    out["full_queue"] = {
        "status": refused.status, "body": refused.body,
        "statuses_at_the_time": {name: client.task(task_id)["status"]
                                 for name, task_id in zip(("fill-1", "fill-2", "fill-3"), fills)},
        "workspace_of_the_refused_task": text_of(copy_of(env, "overflow-target") / "divider.py") == S.DIVIDER_A_BROKEN
        and not (copy_of(env, "overflow-target") / ".aicoder").exists(),
    }

    # -- paths that are not registered ----------------------------------------
    before = service.worker_starts()
    not_registered = {
        "absolute path of a registered copy": str(copy_of(env, "divider-a")),
        "relative path up and down": "../copies/divider-a",
        "a path that does not exist": str(env["run_dir"] / "nowhere"),
        "a name that was never registered": "divider-c",
    }
    answers = {}
    for label, value in not_registered.items():
        answer = client.call("POST", "/tasks", {"workspace": value, "goal": S.GOAL_A,
                                                "idempotencyKey": f"bad-{list(not_registered).index(label)}"})
        answers[label] = {"sent": value, "status": answer.status, "error": answer.body.get("error"),
                          "made_a_task": "id" in answer.body}
        if label == "a name that was never registered":
            api_record("create-400-unregistered", {"method": "POST", "path": "/tasks",
                                                   "body": {"workspace": "divider-c", "goal": S.GOAL_A,
                                                            "idempotencyKey": "bad-3"}}, answer)
    out["unregistered"] = {
        "answers": answers,
        "workers_started_by_them": service.worker_starts() - before,
        "registered_copy_still_as_its_task_left_it": text_of(copy_of(env, "divider-a") / "divider.py")
        == S.DIVIDER_A_FIXED,
    }

    for task_id in fills:
        client.terminal(task_id)
    later = client.create("overflow-target", "overflow")
    ids.append(later.body["id"])
    client.terminal(later.body["id"])
    out["full_queue"]["the_same_request_once_there_is_room"] = {
        "status": later.status, "made_a_task": "id" in later.body}
    out["task_ids"] = ids
    two = out["two_samples"]
    out["pass_conditions"] = {
        "two_samples_ran_at_the_same_time": two["ran_at_the_same_time"] and a["status"] == b["status"] == "succeeded",
        "task_outputs_stay_apart": (
            two["a"]["divider_py"] == S.DIVIDER_A_FIXED and two["b"]["divider_py"] == S.DIVIDER_B_FIXED
            and two["digest_reported_by_a"] == two["digest_of_a_file"]
            and two["digest_reported_by_b"] == two["digest_of_b_file"]
            and two["digest_reported_by_a"] != two["digest_reported_by_b"]
            and two["run_ids_in_a_stream"] == [run_a] and two["run_ids_in_b_stream"] == [run_b] and run_a != run_b
            and two["events_of_a_mentioning_b"] == 0 and two["events_of_b_mentioning_a"] == 0),
        "over_capacity_is_refused_out_right": (
            refused.status == 429 and refused.body["error"] == "queue_full" and refused.body["details"]["capacity"] == 3
            and out["full_queue"]["statuses_at_the_time"] == {"fill-1": "running", "fill-2": "running", "fill-3": "queued"}
            and out["full_queue"]["workspace_of_the_refused_task"] and later.status == 201),
        "unregistered_paths_start_no_process": (
            # 400 either way: a name that is not registered, or something too long to be a name at all
            all(item["status"] == 400 and not item["made_a_task"]
                and item["error"] in ("unknown_workspace", "invalid_request") for item in answers.values())
            and out["unregistered"]["workers_started_by_them"] == 0),
    }
    return clean(out)


# ---------------------------------------------------------------------------
# W7-3  disconnect after the third event, reconnect with the last sequence number
# ---------------------------------------------------------------------------


def w7_3(client: Client, env: dict) -> tuple[dict, dict]:
    out: dict = {"how": "订阅后读到第 3 条事件就关掉连接，带着 Last-Event-ID 重连；Worker 此时还在它的暂停里"}
    task_id = client.create("sse-sample", "sse-1").body["id"]
    client.wait_until(task_id, lambda task: task["lastSeq"] >= 3, timeout=60)

    first = Sse(client, f"/tasks/{task_id}/events")
    got = []
    for _ in range(3):
        event = first.next_event(30)
        assert event is not None, "the stream ended before the third event"
        got.append(event)
    running_view = client.task(task_id)
    api_record("get-200-running", {"method": "GET", "path": f"/tasks/{task_id}"}, client.call("GET", f"/tasks/{task_id}"))
    disconnected_at = now()
    first.close()

    second = Sse(client, f"/tasks/{task_id}/events", last_event_id=got[-1]["id"])
    status_at_reconnect = client.task(task_id)["status"]
    rest = second.read_to_end()
    stream_ended_at = now()
    second.connection.close()
    save("sse/W7-3-connection-1.txt", "\n".join(first.wire) + "\n")
    save("sse/W7-3-connection-2.txt", "\n".join(second.wire) + "\n")

    task = client.terminal(task_id)
    database = client.replay(task_id)
    merged: dict[int, dict] = {}
    for event in got + rest:
        merged.setdefault(event["seq"], event)   # what the application keeps after deduplicating
    application = [merged[key] for key in sorted(merged)]
    seqs = [event["seq"] for event in application]
    database_seqs = [event["seq"] for event in database]
    out["connection_1"] = {"http_status": first.status, "content_type": first.content_type,
                           "events": brief(got), "task_status_when_it_dropped": running_view["status"],
                           "closed_at": disconnected_at.isoformat(timespec="milliseconds")}
    out["connection_2"] = {"sent_header_Last-Event-ID": got[-1]["id"], "http_status": second.status,
                           "task_status_when_it_reconnected": status_at_reconnect, "events": brief(rest),
                           "opened_at": second.opened_at.isoformat(timespec="milliseconds"),
                           "ended_at": stream_ended_at.isoformat(timespec="milliseconds")}
    out["after_deduplicating"] = {
        "seqs": seqs,
        "database_sequence": database_seqs,
        "duplicates_dropped": len(got) + len(rest) - len(seqs),
        "gaps": [n for n in range(1, max(seqs) + 1) if n not in set(seqs)],
        "terminal_events": sum(1 for event in application if event["kind"] == "run_finished"),
        "last_kind": application[-1]["kind"],
        "event_count_field": task["eventCount"], "last_seq_field": task["lastSeq"],
    }
    out["task"] = compact(task)
    out["task_ids"] = [task_id]
    after = out["after_deduplicating"]
    out["pass_conditions"] = {
        "disconnected_after_the_third_event": [e["seq"] for e in got] == [1, 2, 3]
        and running_view["status"] == "running",
        "reconnected_with_the_last_sequence_number": second.status == 200 and rest[0]["seq"] == 4
        and status_at_reconnect == "running",
        "after_deduplicating_it_matches_the_database_sequence": seqs == database_seqs
        and after["duplicates_dropped"] == 0,
        "no_gaps": not after["gaps"] and seqs == list(range(1, len(seqs) + 1))
        and task["eventCount"] == len(seqs) == task["lastSeq"],
        "the_terminal_state_came_once": after["terminal_events"] == 1 and after["last_kind"] == "run_finished",
    }
    raw = {"task": task, "got": got, "rest": rest, "disconnected_at": disconnected_at,
           "reconnected_at": second.opened_at, "stream_ended_at": stream_ended_at}
    return clean(out), raw


# ---------------------------------------------------------------------------
# W7-4  cancel: queued, running, a worker that will not stop
# ---------------------------------------------------------------------------


def w7_4(client: Client, service: Service, env: dict) -> tuple[dict, dict]:
    out: dict = {"how": "取消排队中的任务；取消运行中的任务（Worker 在安全点自己停下）；取消一个停在长命令里的任务"
                        "（宽限时间过后清理进程树）。迟到成功事件只能在服务内部注入，见 Java 测试"}
    ids: list[str] = []
    data_dir = service.data

    # -- queued: two workers are running, the third task has to wait, and it is cancelled while it waits
    fills = [client.create(name, f"fill2-{name}").body["id"] for name in ("fill-1", "fill-2")]
    ids += fills
    for task_id in fills:
        client.running(task_id)
    before = service.worker_starts()
    queued = client.create("queue-target", "queued-1")
    ids.append(queued.body["id"])
    was = client.task(queued.body["id"])["status"]
    cancelled = client.call("POST", f"/tasks/{queued.body['id']}/cancel")
    api_record("cancel-200-queued", {"method": "POST", "path": f"/tasks/{queued.body['id']}/cancel"}, cancelled)
    for task_id in fills:
        client.terminal(task_id)
    time.sleep(1)
    task = client.task(queued.body["id"])
    out["queued"] = {
        "status_before_cancel": was, "cancel_status": cancelled.status, "task": compact(task),
        "workers_started_for_it": service.worker_starts(task["id"]),
        "other_workers_started_meanwhile": service.worker_starts() - before,
        "workspace_untouched": text_of(copy_of(env, "queue-target") / "divider.py") == S.DIVIDER_A_BROKEN
        and not (copy_of(env, "queue-target") / ".aicoder").exists(),
        "events": task["eventCount"],
    }

    # -- running: it stops at its next safe point ------------------------------
    task_id = client.create("cancel-sample", "cancel-1").body["id"]
    ids.append(task_id)
    running = client.wait_until(task_id, lambda task: (copy_of(env, "cancel-sample") / "a.txt").is_file()
                           and task["lastEventKind"] == "op_started" and task["lastSeq"] >= 15, timeout=60)
    pid = running["workerPid"]
    watch = StopFileWatch(data_dir / "stop" / f"{task_id}.stop")
    watch.start()
    asked_at = now()
    graceful = client.call("POST", f"/tasks/{task_id}/cancel")
    answered_at = now()
    watch.stop()
    api_record("cancel-200-stopped-at-its-safe-point", {"method": "POST", "path": f"/tasks/{task_id}/cancel"}, graceful)
    task = client.task(task_id)
    events = client.replay(task_id)
    files = workspace_files(copy_of(env, "cancel-sample"))
    out["stopped_at_its_safe_point"] = {
        "cancel_status": graceful.status, "took_ms": ms(asked_at, answered_at), "task": compact(task),
        "stop_file": {"first_seen": watch.first_seen, "last_seen": watch.last_seen},
        "last_event": {"seq": events[-1]["seq"], "kind": events[-1]["kind"],
                       "status": events[-1]["data"]["payload"].get("status"),
                       "finish_reason": events[-1]["data"]["payload"].get("finish_reason")},
        "a_txt": text_of(copy_of(env, "cancel-sample") / "a.txt"),
        "b_txt": text_of(copy_of(env, "cancel-sample") / "b.txt"),
        "worker_alive_after": pid_alive(pid),
        "asked_at": asked_at.isoformat(timespec="milliseconds"),
        "answered_at": answered_at.isoformat(timespec="milliseconds"),
    }
    out["stopped_at_its_safe_point"]["six_seconds_later"] = {
        **stable_after(client, task, copy_of(env, "cancel-sample"), 6, files),
        "b_txt": text_of(copy_of(env, "cancel-sample") / "b.txt"),
        "stop_file_gone": not (data_dir / "stop" / f"{task_id}.stop").exists()}

    # -- running: it will not stop in time, so its process tree is ended -------
    task_id = client.create("hold-cancel", "hold-1").body["id"]
    ids.append(task_id)
    running = client.wait_until(task_id, lambda task: (copy_of(env, "hold-cancel") / "a.txt").is_file()
                           and task["lastEventKind"] == "op_started" and task["lastSeq"] >= 15, timeout=60)
    pid = running["workerPid"]
    watch = StopFileWatch(data_dir / "stop" / f"{task_id}.stop")
    watch.start()
    asked_at = now()
    forced = client.call("POST", f"/tasks/{task_id}/cancel", timeout=240)
    answered_at = now()
    watch.stop()
    api_record("cancel-200-process-tree-ended", {"method": "POST", "path": f"/tasks/{task_id}/cancel"}, forced)
    task = client.task(task_id)
    events = client.replay(task_id)
    files = workspace_files(copy_of(env, "hold-cancel"))
    out["did_not_stop_in_time"] = {
        "cancel_status": forced.status, "took_ms": ms(asked_at, answered_at), "grace_s": GRACE_SECONDS,
        "task": compact(task),
        "stop_file": {"first_seen": watch.first_seen, "last_seen": watch.last_seen},
        "worker_alive_after": pid_alive(pid),
        "run_finished_in_the_stream": sum(1 for e in events if e["kind"] == "run_finished"),
        "b_txt": text_of(copy_of(env, "hold-cancel") / "b.txt"),
        "asked_at": asked_at.isoformat(timespec="milliseconds"),
        "answered_at": answered_at.isoformat(timespec="milliseconds"),
    }
    out["did_not_stop_in_time"]["six_seconds_later"] = {
        **stable_after(client, task, copy_of(env, "hold-cancel"), 6, files),
        "b_txt": text_of(copy_of(env, "hold-cancel") / "b.txt"),
        "stop_file_gone": not (data_dir / "stop" / f"{task_id}.stop").exists()}

    # -- a finished task cannot be cancelled ----------------------------------
    done = out["stopped_at_its_safe_point"]["task"]["id"]
    finished = client.call("POST", f"/tasks/{done}/cancel")
    api_record("cancel-409-already-finished", {"method": "POST", "path": f"/tasks/{done}/cancel"}, finished)
    out["a_finished_task"] = {"status": finished.status, "error": finished.body.get("error")}
    out["task_ids"] = ids
    return clean(out), {"graceful": out["stopped_at_its_safe_point"],
                        "forced": out["did_not_stop_in_time"]}


def conditions_w7_4(out: dict, java_tests: list[dict]) -> None:
    """The pass conditions, once the Java suite has run (the late success is injected there)."""
    queued, graceful, forced = out["queued"], out["stopped_at_its_safe_point"], out["did_not_stop_in_time"]
    later = forced["six_seconds_later"]
    names = ("aSuccessThatArrivesAfterTheCancelIsNotAccepted", "theDatabaseItselfRefusesALateSuccessLine",
             "aRealSuccessLineFromAnotherRunCannotEndACancelledTask",
             "cancellingARunningTaskEndsItsWorkerAndThenConfirmsTheCancel")
    injected = [test for test in java_tests if test["name"] in names]
    out["late_success_is_injected_in_the_java_tests"] = [
        {key: test[key] for key in ("class", "name", "seconds", "passed", "worker")} for test in injected]
    out["pass_conditions"] = {
        "a_queued_task_cancelled_never_starts": (
            queued["status_before_cancel"] == "queued" and queued["cancel_status"] == 200
            and queued["task"]["status"] == "cancelled" and queued["task"]["finishReason"] == "cancelled_before_start"
            and queued["workers_started_for_it"] == 0 and queued["other_workers_started_meanwhile"] == 0
            and queued["workspace_untouched"] and queued["events"] == 0),
        "a_running_task_is_stopped_then_the_cancel_is_confirmed": (
            graceful["cancel_status"] == 200 and graceful["task"]["status"] == "cancelled"
            and graceful["task"]["finishReason"] == "user_cancelled" and graceful["task"]["exitCode"] == 6
            and graceful["last_event"]["kind"] == "run_finished"
            and graceful["a_txt"] == "first\n" and graceful["b_txt"] is None
            and graceful["six_seconds_later"]["b_txt"] is None and not graceful["worker_alive_after"]
            and graceful["six_seconds_later"]["stop_file_gone"]
            and graceful["stop_file"]["first_seen"] is not None),
        "when_it_does_not_stop_in_time_its_process_tree_is_ended": (
            forced["cancel_status"] == 200 and forced["task"]["status"] == "cancelled"
            and "已结束它的进程树" in forced["task"]["reason"] and forced["took_ms"] >= GRACE_SECONDS * 1000
            and not forced["worker_alive_after"] and forced["b_txt"] is None and later["b_txt"] is None
            and forced["run_finished_in_the_stream"] == 0 and later["stop_file_gone"]),
        "nothing_is_written_after_the_cancel": all(
            part["six_seconds_later"]["files_unchanged"] and part["six_seconds_later"]["version_unchanged"]
            and part["six_seconds_later"]["event_count_unchanged"] and part["six_seconds_later"]["status"] == "cancelled"
            for part in (graceful, forced)),
        "a_late_success_does_not_overwrite_the_terminal_state": len(injected) == 4
        and all(test["passed"] for test in injected),
        "the_outcome_is_the_workers_own_when_it_stopped_itself": (
            graceful["last_event"]["status"] == "cancelled" and graceful["last_event"]["finish_reason"] == "user_cancelled"
            and graceful["task"]["lateEventsDropped"] == 0),
    }


# ---------------------------------------------------------------------------
# W7-5  a worker that is killed or crashes; the service killed and restarted
# ---------------------------------------------------------------------------


def w7_5(client: Client, service: Service, env: dict) -> tuple[dict, Client]:
    out: dict = {"how": "用 taskkill /T /F 从外面结束 Worker 的整棵进程树；让 Worker 在写入后自己崩溃；"
                        "再强制结束服务进程并重新启动（同一个数据库）"}
    ids: list[str] = []

    # -- the worker is killed from outside ------------------------------------
    task_id = client.create("kill-sample", "kill-1").body["id"]
    ids.append(task_id)
    running = client.wait_until(task_id, lambda task: (copy_of(env, "kill-sample") / "a.txt").is_file()
                           and task["lastEventKind"] == "op_started" and task["lastSeq"] >= 15, timeout=60)
    pid, last_seq = running["workerPid"], running["lastSeq"]
    killed = kill_tree(pid)   # while the worker is inside its pause
    task = client.terminal(task_id)
    events = client.replay(task_id)
    api_record("get-200-interrupted", {"method": "GET", "path": f"/tasks/{task_id}"}, client.call("GET", f"/tasks/{task_id}"))
    files = workspace_files(copy_of(env, "kill-sample"))
    later = stable_after(client, task, copy_of(env, "kill-sample"), 6, files)
    out["killed_from_outside"] = {
        "how": killed, "last_seq_at_the_time": last_seq,
        "task": compact(task),
        "result": task["result"],
        "run_finished_in_the_stream": sum(1 for e in events if e["kind"] == "run_finished"),
        "run_started_in_the_stream": sum(1 for e in events if e["kind"] == "run_started"),
        "worker_gone": not pid_alive(pid),
        "six_seconds_later": {**later, "b_txt": text_of(copy_of(env, "kill-sample") / "b.txt"),
                              "version": client.task(task_id)["version"], "event_count": client.task(task_id)["eventCount"]},
    }

    # -- the worker crashes by itself -----------------------------------------
    task_id = client.create("crash-sample", "crash-1").body["id"]
    ids.append(task_id)
    task = client.terminal(task_id)
    out["crashed"] = {
        "how": "登记列表给这个工作区设了 AICODER_FAULT=w5_after_write：写入之后进程自己退出",
        "task": compact(task),
        "divider_py_on_disk": text_of(copy_of(env, "crash-sample") / "divider.py") == S.DIVIDER_A_FIXED,
        "result": task["result"],
    }

    # -- the service is killed and restarted ----------------------------------
    hold = client.create("restart-hold", "restart-1").body["id"]
    hold2 = client.create("restart-hold-2", "restart-2").body["id"]
    ids += [hold, hold2]
    for each, name in ((hold, "restart-hold"), (hold2, "restart-hold-2")):
        client.wait_until(each, lambda task, sample=name: (copy_of(env, sample) / "a.txt").is_file()
                          and task["lastEventKind"] == "op_started" and task["lastSeq"] >= 15, timeout=60)
    queued = client.create("restart-queued", "restart-3").body["id"]
    ids.append(queued)
    before = {name: client.task(task_id) for name, task_id in (("running", hold), ("running_2", hold2), ("queued", queued))}
    pids = [before["running"]["workerPid"], before["running_2"]["workerPid"]]
    # the task is still running: read the count off the task, a replay would wait for the stream to end
    events_before = before["running"]["eventCount"]
    out["before_the_crash"] = {
        "generation": service.generation,
        "tasks": {name: compact(task) for name, task in before.items()},
        "events_of_the_running_task": events_before,
        "b_txt_of_the_running_task": text_of(copy_of(env, "restart-hold") / "b.txt"),
    }
    out["the_crash"] = {"service_exit_code": service.kill(), "at": now().isoformat(timespec="milliseconds")}
    out["the_workers_outlived_the_service"] = [pid_alive(each) for each in pids]
    out["b_txt_while_the_service_is_down"] = text_of(copy_of(env, "restart-hold") / "b.txt")
    client = Client(service.start().port)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and any(pid_alive(each) for each in pids):
        time.sleep(0.1)
    after = {name: client.task(task_id) for name, task_id in (("running", hold), ("running_2", hold2), ("queued", queued))}
    replay = len(client.replay(hold))
    again = client.create("restart-hold", "restart-1")
    time.sleep(1)
    out["after_the_restart"] = {
        "generation": service.generation,
        "tasks": {name: compact(task) for name, task in after.items()},
        "the_workers_of_the_old_instance": [pid_alive(each) for each in pids],
        "events_of_the_running_task": replay,
        "b_txt_of_the_running_task": text_of(copy_of(env, "restart-hold") / "b.txt"),
        "divider_py_of_the_queued_task": text_of(copy_of(env, "restart-queued") / "divider.py"),
        "the_same_request_again": {"status": again.status, "same_task": again.body.get("id") == hold},
        "recovery_lines_in_the_log": [line[line.index(" ") + 1:] for line in service.log_text().splitlines()
                                      if "TaskLifecycle" in line],
    }
    killed, crashed, restart, was = out["killed_from_outside"], out["crashed"], out["after_the_restart"], out["before_the_crash"]
    out["task_ids"] = ids
    out["pass_conditions"] = {
        "a_worker_without_a_trusted_terminal_state_is_interrupted": (
            killed["task"]["status"] == "interrupted" and killed["task"]["finishReason"] == "no_terminal_state"
            and killed["result"] is None and killed["run_finished_in_the_stream"] == 0),
        "the_query_shows_the_last_event_and_the_reason": (
            killed["task"]["lastSeq"] == last_seq and killed["task"]["lastEventKind"] == "op_started"
            and "没有可信终态" in killed["task"]["reason"] and "不会自动重新提交" in killed["task"]["reason"]),
        "nothing_is_resubmitted": killed["six_seconds_later"]["version"] == killed["task"]["version"]
        and killed["six_seconds_later"]["event_count"] == killed["task"]["eventCount"]
        and killed["run_started_in_the_stream"] == 1 and killed["six_seconds_later"]["b_txt"] is None,
        "a_crashed_worker_is_interrupted_too": crashed["task"]["status"] == "interrupted"
        and crashed["task"]["exitCode"] == 137 and crashed["result"] is None and crashed["divider_py_on_disk"],
        "after_a_restart_what_was_left_is_interrupted": (
            restart["tasks"]["running"]["status"] == "interrupted"
            and restart["tasks"]["running"]["finishReason"] == "service_restarted"
            and "已结束它" in restart["tasks"]["running"]["reason"]
            and restart["tasks"]["running_2"]["status"] == "interrupted"
            and restart["tasks"]["queued"]["status"] == "interrupted"
            and restart["tasks"]["queued"]["workerPid"] is None
            and "还在排队" in restart["tasks"]["queued"]["reason"]
            and all("不会自动重新提交" in task["reason"] for task in restart["tasks"].values())),
        "the_orphans_of_the_old_instance_are_ended": out["the_workers_outlived_the_service"] == [True, True]
        and restart["the_workers_of_the_old_instance"] == [False, False]
        and restart["b_txt_of_the_running_task"] is None,
        "the_events_before_the_crash_are_all_there_and_nothing_runs_again": (
            restart["events_of_the_running_task"] == was["events_of_the_running_task"]
            and restart["the_same_request_again"] == {"status": 200, "same_task": True}
            and restart["divider_py_of_the_queued_task"] == S.DIVIDER_A_BROKEN),
    }
    return clean(out), client


# ---------------------------------------------------------------------------
# the Java test suite
# ---------------------------------------------------------------------------


def java_tests() -> list[dict]:
    reports = SERVER / "target" / "surefire-reports"
    shutil.rmtree(reports, ignore_errors=True)
    proc = subprocess.run([maven(), "-B", "-f", "pom.xml", "test"], cwd=str(SERVER), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    save("java_tests_output.txt", proc.stdout + proc.stderr)
    tests = []
    for report in sorted(reports.glob("TEST-*.xml")):
        for case in ElementTree.parse(report).getroot().iter("testcase"):
            tests.append({
                "class": case.get("classname").split(".")[-1], "name": case.get("name"),
                "seconds": float(case.get("time")),
                "passed": all(case.find(tag) is None for tag in ("failure", "error", "skipped")),
                "worker": "real Python" if case.get("classname").endswith(("RealWorkerTest", "ServiceRestartTest"))
                else "real processes" if case.get("classname").endswith("ProcessesTest") else "fake",
            })
    save("java-tests.json", {"command": "mvn -B -o -f aicoder-server/pom.xml test", "exit_code": proc.returncode,
                             "tests": len(tests), "passed": sum(1 for test in tests if test["passed"]),
                             "cases": tests})
    return tests


# ---------------------------------------------------------------------------
# the life of two tasks, and the diagrams drawn from them
# ---------------------------------------------------------------------------


def timelines(sse: dict, sse_raw: dict, cancel_raw: dict) -> None:
    """The life of the W7-3 task and of the two cancelled tasks, as recorded —
    every point relative to its task's creation — and the diagrams drawn from them."""
    task = sse_raw["task"]
    created = when(task["createdAt"])

    def point(who: str, what: str, moment: datetime) -> dict:
        return {"t_ms": ms(created, moment), "at": moment.isoformat(timespec="milliseconds"), "who": who, "what": what}

    subscription = [
        point("client", "POST /tasks；任务建立（queued）", created),
        point("service", "Worker 启动（running）", when(task["startedAt"])),
        *[point("client", f"连接 1 收到第 {event['seq']} 条 {event['kind']}", when(event["received_at"]))
          for event in sse_raw["got"]],
        point("client", "连接 1 断开", sse_raw["disconnected_at"]),
        point("client", f"连接 2：Last-Event-ID: {sse_raw['got'][-1]['id']}", sse_raw["reconnected_at"]),
        *[point("client", f"连接 2 收到第 {event['seq']} 条 {event['kind']}", when(event["received_at"]))
          for event in sse_raw["rest"]],
        point("service", f"终态 {task['status']} / {task['finishReason']}", when(task["finishedAt"])),
        point("client", "流结束", sse_raw["stream_ended_at"]),
    ]

    def messages(part: dict, script: list[tuple[str, str, str, str]]) -> list[dict]:
        """(from, to, what, moment) with times relative to that task's creation."""
        start = when(part["task"]["createdAt"])
        return [{"t_ms": ms(start, when(part[moment])), "at": part[moment], "from": source, "to": target, "what": what}
                for source, target, what, moment in script if part.get(moment)]

    graceful, forced = cancel_raw["graceful"], cancel_raw["forced"]
    stop_graceful = {"task": graceful["task"], "startedAt": graceful["task"]["startedAt"], "asked_at": graceful["asked_at"],
                     "finishedAt": graceful["task"]["finishedAt"], "answered_at": graceful["answered_at"],
                     **graceful["stop_file"]}
    stop_forced = {"task": forced["task"], "asked_at": forced["asked_at"], "finishedAt": forced["task"]["finishedAt"],
                   "answered_at": forced["answered_at"], **forced["stop_file"]}
    cancel = messages(stop_graceful, [
        ("S", "W", "Worker 启动；随后写入 a.txt，进入 4 秒的暂停", "startedAt"),
        ("C", "S", "POST /tasks/{id}/cancel", "asked_at"),
        ("S", "D", "running → cancelling（版本加一）", "asked_at"),
        ("S", "W", "写停止文件：请求正常停止", "first_seen"),
        ("W", "S", "暂停结束，下一个安全点看到停止请求：run_finished cancelled / user_cancelled", "finishedAt"),
        ("S", "D", "cancelling → cancelled，终态事件，同一个事务", "finishedAt"),
        ("S", "C", "200 {status: cancelled}——取消被确认", "answered_at"),
    ])
    after_grace = messages(stop_forced, [
        ("C", "S", "POST /tasks/{id}/cancel", "asked_at"),
        ("S", "W", "写停止文件；Worker 停在 20 秒的长命令里，不会很快停下", "first_seen"),
        ("S", "S", f"宽限 {GRACE_SECONDS} 秒过去，它没有停", "last_seen"),
        ("S", "W", "结束整棵进程树（没有终态）", "finishedAt"),
        ("S", "D", "cancelling → cancelled（cancelled_by_user），理由写明已结束进程树", "finishedAt"),
        ("S", "C", "200 {status: cancelled}", "answered_at"),
    ])
    save("timeline/task-timeline.json", clean({
        "subscription_task": task["id"], "subscription": subscription,
        "cancel_task": graceful["task"]["id"], "cancel": cancel,
        "cancel_after_the_grace_period_task": forced["task"]["id"], "cancel_after_the_grace_period": after_grace}))
    save("timeline/task-timeline.md", diagrams(sse, sse_raw, subscription, cancel, after_grace))


def diagrams(sse: dict, sse_raw: dict, subscription: list, cancel: list, after_grace: list) -> str:
    who = {"C": "客户端", "S": "任务服务（Java）", "D": "数据库（H2）", "W": "Worker（aicoder exec）"}
    got, rest, task = sse_raw["got"], sse_raw["rest"], sse_raw["task"]

    def stamp(point: dict) -> str:
        return f"[T+{point['t_ms']} ms]"

    lines = [
        "# 任务时序图",
        "",
        "三张图都由 `w7_evidence.py` 从实测的记录生成（[task-timeline.json](task-timeline.json)），不是手画的。"
        "时间是相对任务创建时刻的毫秒数；任务是真实的服务进程（`java -jar`）带着真实的 `aicoder exec` Worker"
        "（脚本模型）跑出来的。",
        "",
        "## 一次订阅：断线与续传（W7-3）",
        "",
        "```mermaid",
        "sequenceDiagram",
        "    autonumber",
        "    participant C as 客户端",
        "    participant S as 任务服务（Java）",
        "    participant D as 数据库（H2）",
        "    participant W as Worker（aicoder exec）",
        f"    C->>S: POST /tasks {stamp(subscription[0])}",
        "    S->>D: tasks：queued，version 1",
        "    S-->>C: 201 Created",
        f"    S->>D: queued → running（WHERE version = 1）{stamp(subscription[1])}",
        f"    S->>W: 启动进程，--stop-file …{stamp(subscription[1])}",
    ]
    received_on_1 = subscription[2:2 + len(got)]
    for index, event in enumerate(got):
        lines.append(f"    W-->>S: 第 {event['seq']} 行 {event['kind']} {stamp(received_on_1[index])}")
        lines.append(f"    S->>D: task_events seq {event['seq']}")
        lines.append(f"    S-->>C: SSE id:{event['id']} event:{event['kind']}")
    disconnected = subscription[2 + len(got)]
    reconnected = subscription[3 + len(got)]
    received_on_2 = subscription[4 + len(got):4 + len(got) + len(rest)]
    lines += [
        f"    Note over C: 收到第 3 条之后断开 {stamp(disconnected)}",
        f"    C->>S: GET /tasks/{{id}}/events，Last-Event-ID: {got[-1]['id']} {stamp(reconnected)}",
        "    S-->>C: 响应头立刻发出（注释行 : open）",
        f"    S-->>C: 从数据库重放 seq > {got[-1]['id']}",
        "    Note over W: 暂停 4 秒（python wait.py 4）",
        f"    W-->>S: 第 {rest[0]['seq']} 行 {rest[0]['kind']} … {stamp(received_on_2[0])}",
        f"    S-->>C: SSE id:{rest[0]['id']} …",
        f"    W-->>S: 第 {rest[-1]['seq']} 行 run_finished（{task['status']} / {task['finishReason']}）",
        f"    S->>D: 终态与最后一条事件，同一个事务 {stamp(subscription[-2])}",
        f"    S-->>C: SSE id:{rest[-1]['id']}，然后流结束 {stamp(subscription[-1])}",
        "    C->>S: GET /tasks/{id}",
        f"    S-->>C: 200 {{status: {task['status']}, eventCount: {task['eventCount']}}}",
        "```",
        "",
        "| T+ms | 谁 | 发生了什么 |",
        "|---:|---|---|",
    ]
    named = {"client": "客户端", "service": "任务服务"}
    lines += [f"| {point['t_ms']} | {named[point['who']]} | {point['what']} |" for point in subscription]

    def sequence(title: str, intro: str, points: list, participants: str) -> list[str]:
        block = ["", f"## {title}", "", intro, "", "```mermaid", "sequenceDiagram", "    autonumber", *participants]
        for point in points:
            block.append(f"    {point['from']}->>{point['to']}: {point['what']} {stamp(point)}")
        block += ["```", "", "| T+ms | 从 | 到 | 发生了什么 |", "|---:|---|---|---|"]
        block += [f"| {point['t_ms']} | {who[point['from']]} | {who[point['to']]} | {point['what']} |" for point in points]
        return block

    lines += sequence(
        "一次取消：先请求，Worker 自己停下（W7-4）",
        "Worker 正停在 4 秒的暂停里。停止文件写下之后，它在下一个安全点——暂停结束、第二次写入之前——"
        "以 `cancelled` 结束，退出码 6。`b.txt` 从未被写入。",
        cancel,
        ["    participant C as 客户端", "    participant S as 任务服务（Java）", "    participant D as 数据库（H2）",
         "    participant W as Worker（aicoder exec）"])
    lines += sequence(
        "宽限时间过了还不停：清理进程树（W7-4）",
        "Worker 停在 20 秒的长命令里，看不到停止请求。宽限时间过去之后服务结束它的整棵进程树，"
        "以 `cancelled / cancelled_by_user` 结案，理由里写明是怎么停的。`b.txt` 同样从未被写入。",
        after_grace,
        ["    participant C as 客户端", "    participant S as 任务服务（Java）", "    participant D as 数据库（H2）",
         "    participant W as Worker（停在长命令里）"])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# environment, build, main
# ---------------------------------------------------------------------------


def environment() -> dict:
    def run(*argv: str) -> str:
        proc = subprocess.run([shutil.which(argv[0]) or argv[0], *argv[1:]], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        return next((line.strip() for line in (proc.stdout + proc.stderr).splitlines() if line.strip()), "")
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return clean({
        "platform": platform.platform(), "python": platform.python_version(),
        "java": run("java", "-version"), "maven": run("mvn.cmd" if os.name == "nt" else "mvn", "-version"),
        "spring_boot": "3.5.16", "h2": "2.3.232",
        "head": head,
        "api_key_in_environment": sorted(k for k in os.environ if k.endswith("_API_KEY")),
    })


def build() -> None:
    proc = subprocess.run([maven(), "-B", "-q", "-f", "pom.xml", "-DskipTests", "package"], cwd=str(SERVER),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode or not JAR.is_file():
        raise RuntimeError(f"the jar could not be built:\n{proc.stdout}\n{proc.stderr}")


def check() -> int:
    failed = []
    for case in ("W7-1", "W7-2", "W7-3", "W7-4", "W7-5"):
        data = json.loads((HERE / "cases" / f"{case}.json").read_text(encoding="utf-8"))
        conditions = data["pass_conditions"]
        failed += [f"{case}: {name}" for name, ok in conditions.items() if not ok]
        print(f"{case}: {sum(1 for ok in conditions.values() if ok)}/{len(conditions)} pass conditions", file=sys.stderr)
    for line in failed:
        print("NOT MET", line, file=sys.stderr)
    return 1 if failed else 0


def main() -> int:
    run_dir = Path(tempfile.mkdtemp(prefix="aicoder-w7-evidence-"))
    service = None
    try:
        env = S.prepare(run_dir)
        env["run_dir"] = run_dir
        save("workspaces.json", (env["registry"]).read_text(encoding="utf-8"))
        print("building the jar …", file=sys.stderr)
        build()
        save("environment.json", {**environment(), "jar_bytes": JAR.stat().st_size})
        print("starting the service …", file=sys.stderr)
        service = Service(run_dir, env["registry"]).start()
        client = Client(service.port)

        print("W7-1 …", file=sys.stderr)
        out1 = w7_1(client, env)
        print("W7-2 …", file=sys.stderr)
        out2 = w7_2(client, service, env)
        print("W7-3 …", file=sys.stderr)
        out3, raw3 = w7_3(client, env)
        print("W7-4 …", file=sys.stderr)
        out4, raw4 = w7_4(client, service, env)
        print("W7-5 (the service is killed and restarted here) …", file=sys.stderr)
        out5, client = w7_5(client, service, env)
        first_log = service.log_text(1)
        service.kill()   # the second instance has done its part
        second_log = service.log_text(2)
    finally:
        if service is not None and service.process is not None and service.process.poll() is None:
            service.process.kill()
    out1["service_log"] = excerpt(first_log, out1["task_ids"])
    out2["service_log"] = excerpt(first_log, out2["task_ids"])
    out3["service_log"] = excerpt(first_log, out3["task_ids"])
    out4["service_log"] = excerpt(first_log, out4["task_ids"])
    out5["service_log_before_the_crash"] = excerpt(first_log, out5["task_ids"])
    out5["service_log_after_the_restart"] = excerpt(second_log, out5["task_ids"])
    for name, data in (("W7-1", out1), ("W7-2", out2), ("W7-3", out3), ("W7-5", out5)):
        save(f"cases/{name}.json", data)

    # The Java suite runs once the service is gone, so that it does not compete with it for the machine.
    # Its result completes W7-4: the late success can only be injected inside the service.
    print("the Java test suite …", file=sys.stderr)
    conditions_w7_4(out4, java_tests())
    save("cases/W7-4.json", out4)
    timelines(out3, raw3, raw4)
    shutil.rmtree(run_dir, ignore_errors=True)
    return check()


if __name__ == "__main__":
    sys.exit(main())
